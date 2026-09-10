# payments/serializers.py

from decimal import Decimal

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from core.constants import DEFAULT_CURRENCY, MIN_BALANCE_TOPUP_AMOUNT
from core.validators import validate_phone
from .models import Payment, PaymentProvider, TariffDebt, ServiceFeeDebt, DebtSettlement
from accounts.models import Tariff


class PaymentProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentProvider
        fields = ['id', 'name', 'slug', 'is_active', 'is_default',
                  'commission_percent', 'commission_fixed', 'handler_class', 'payment_link_ttl_minutes']


class PaymentSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField(read_only=True)
    booking = serializers.PrimaryKeyRelatedField(read_only=True)
    booking_number = serializers.CharField(source='booking.booking_number', read_only=True, default=None)
    booking_status = serializers.CharField(source='booking.status', read_only=True, default=None)
    tariff = serializers.PrimaryKeyRelatedField(read_only=True)
    provider = PaymentProviderSerializer(read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'user', 'booking', 'booking_number', 'booking_status', 'tariff', 'provider',
            'amount', 'currency', 'commission', 'amount_after_commission',
            'price_adjustment_type', 'price_adjustment_value', 'base_amount',
            'refund_penalty_amount', 'refund_provider_fee_amount', 'refund_amount', 'refund_requested_at',
            'refunded_amount', 'refunded_at',
            'payment_type', 'status', 'external_id', 'external_status',
            'payment_url', 'payment_token', 'customer_email',
            'customer_name', 'customer_phone', 'metadata',
            'created_at', 'updated_at', 'paid_at'
        ]


class PaymentCreateSerializer(serializers.ModelSerializer):
    """
    Оплата ЧЕРЕЗ НАШ провайдер вручную, напрямую владельцем/менеджером —
    только пополнение баланса или подписка платформы. Оплата проживания
    (payment_type=manual) фиксируется отдельно через
    POST /bookings/{id}/record_manual_payment/ (не через этот эндпоинт —
    там своя логика расчёта суммы по гарантии/остатку). Сервисный сбор
    (payment_type=service_fee) создаётся только автоматически при
    бронировании через виджет (payments.services.create_booking_service_fee_payment) —
    его нельзя инициировать вручную здесь.
    """
    provider_id = serializers.PrimaryKeyRelatedField(
        source='provider',
        queryset=PaymentProvider.objects.filter(is_active=True),
        required=False,
        allow_null=True,
        write_only=True
    )
    tariff_id = serializers.PrimaryKeyRelatedField(
        source='tariff',
        queryset=Tariff.objects.filter(is_active=True),
        required=False,
        allow_null=True,
        write_only=True
    )
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, required=False)
    payment_type = serializers.ChoiceField(
        choices=[c for c in Payment.PAYMENT_TYPES if c[0] in ('balance', 'subscription')], required=True,
    )
    customer_email = serializers.EmailField(required=True)
    customer_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    customer_phone = serializers.CharField(
        max_length=20, required=False, allow_blank=True, validators=[validate_phone]
    )
    metadata = serializers.JSONField(required=False, default=dict)

    class Meta:
        model = Payment
        fields = [
            'provider_id', 'tariff_id', 'amount', 'payment_type',
            'customer_email', 'customer_name', 'customer_phone', 'metadata'
        ]

    def validate(self, data):
        tariff = data.get('tariff')
        payment_type = data.get('payment_type')

        if payment_type == 'subscription':
            if not tariff:
                raise serializers.ValidationError(
                    {"detail": _("Для оплаты подписки необходимо указать tariff_id")}
                )
            return data

        if not data.get('amount'):
            raise serializers.ValidationError({"detail": _("Необходимо указать amount")})

        # Баланс пока только в валюте платформы (RUB) — currency у
        # Payment для этого типа не выбирается клиентом.
        min_amount = MIN_BALANCE_TOPUP_AMOUNT.get(DEFAULT_CURRENCY)
        amount = data.get('amount')
        if min_amount is not None and amount is not None and amount < min_amount:
            raise serializers.ValidationError({
                "detail": _("Минимальная сумма пополнения баланса — %(min)s %(currency)s") % {
                    'min': min_amount, 'currency': DEFAULT_CURRENCY,
                }
            })

        return data

    def create(self, validated_data):
        request = self.context['request']
        user = request.user

        # Оплата подписки идёт через общую функцию (те же проверки на
        # дубли и лимиты тарифа, что и в /api/tariffs/{id}/subscribe/)
        if validated_data.get('payment_type') == 'subscription':
            from .services import create_subscription_payment
            return create_subscription_payment(user, validated_data['tariff'], validated_data.get('provider'))

        validated_data['user'] = user

        # Если провайдер не указан, берём дефолтный
        if not validated_data.get('provider'):
            provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
            if not provider:
                raise serializers.ValidationError({"detail": _("Нет активного провайдера по умолчанию")})
            validated_data['provider'] = provider

        # customer_name необязателен на входе (фронт может его не прислать) —
        # это пополнение баланса владельцем самого себя, а не гостем, поэтому
        # при пропуске подставляем самого владельца, чтобы поле не было пустым.
        if not validated_data.get('customer_name'):
            validated_data['customer_name'] = user.get_full_name() or user.company_name or user.username

        # currency не приходит с фронта (баланс пополняется в валюте самого
        # владельца, выбирать её незачем) — явно из профиля, а не тихий
        # дефолт модели (Payment.currency default='RUB'), который бы молча
        # разошёлся с валютой владельца, если она когда-нибудь станет не RUB.
        validated_data['currency'] = user.currency

        payment = Payment.objects.create(**validated_data, status='created')
        payment.calculate_commission()
        payment.save()

        # Вызываем обработчик провайдера
        from .handlers import get_handler
        handler = get_handler(payment.provider)
        result = handler.create_payment(payment)

        payment.external_id = result['external_id']
        payment.payment_url = result['payment_url']
        payment.external_status = result['external_status']
        payment.status = 'pending'
        payment.save()

        return payment


class PaymentRefundSerializer(serializers.Serializer):
    """Тело запроса для PaymentViewSet.refund — только для payment_type='manual', см. Payment.process_refund."""
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0.01'),
        help_text='Сумма частичного возврата. Если не указана — возвращается весь остаток '
                   '(amount - refunded_amount). Применимо только к payment_type=manual — '
                   'service_fee возвращается только целиком.'
    )


class TariffDebtSerializer(serializers.ModelSerializer):
    # CharField(read_only=True), а не ReadOnlyField() — источник это @property
    # (f'TD-{id:06d}'), не модельное поле; ReadOnlyField не даёт drf-spectacular
    # вывести тип корректно.
    reference = serializers.CharField(read_only=True)
    tariff_name = serializers.CharField(source='tariff.name', read_only=True, default=None)
    addon_name = serializers.CharField(source='addon.name', read_only=True, default=None)
    is_settled = serializers.SerializerMethodField()

    class Meta:
        model = TariffDebt
        fields = [
            'id', 'reference', 'tariff', 'tariff_name', 'addon', 'addon_name',
            'amount', 'month', 'accrued_at', 'settlement', 'is_settled',
        ]

    @extend_schema_field(bool)
    def get_is_settled(self, obj):
        return obj.settlement_id is not None


class ServiceFeeDebtSerializer(serializers.ModelSerializer):
    reference = serializers.CharField(read_only=True)
    is_settled = serializers.SerializerMethodField()

    class Meta:
        model = ServiceFeeDebt
        fields = [
            'id', 'reference', 'booking', 'amount', 'month', 'accrued_at',
            'is_reversed', 'reversed_at', 'settlement', 'is_settled',
        ]

    @extend_schema_field(bool)
    def get_is_settled(self, obj):
        return obj.settlement_id is not None


class DebtSettlementSerializer(serializers.ModelSerializer):
    # DecimalField(read_only=True), а не ReadOnlyField() — та же причина, что
    # у TariffDebtSerializer.reference выше (источник — @property).
    total_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    settled_by = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = DebtSettlement
        fields = [
            'id', 'tariff_debt_amount', 'service_fee_debt_amount', 'bonus_amount',
            'from_balance_amount', 'total_amount', 'settled_via', 'payment', 'settled_by', 'created_at',
        ]


class DebtPreviewSerializer(serializers.Serializer):
    """Ответ DebtViewSet.preview — сумма к оплате ДО подтверждения, без побочных эффектов."""
    tariff_total = serializers.DecimalField(max_digits=10, decimal_places=2)
    fee_total = serializers.DecimalField(max_digits=10, decimal_places=2)
    bonus_total = serializers.DecimalField(max_digits=10, decimal_places=2)
    payable_amount = serializers.DecimalField(max_digits=10, decimal_places=2)


class DebtActionSerializer(serializers.Serializer):
    """
    Тело запроса для DebtViewSet.pay/mark_paid/writeoff/preview — единая
    гранулярность выбора долга для погашения (по прецеденту раздела 4
    плана): конкретные позиции (обоих реестров сразу), месяц (резолвится в
    позиции ОБОИХ реестров за этот месяц), или всё сразу, если не передано
    ничего.
    """
    months = serializers.ListField(child=serializers.DateField(), required=False, allow_null=True)
    tariff_debt_ids = serializers.ListField(child=serializers.IntegerField(), required=False, allow_null=True)
    service_fee_debt_ids = serializers.ListField(child=serializers.IntegerField(), required=False, allow_null=True)
    provider_id = serializers.IntegerField(required=False, allow_null=True)