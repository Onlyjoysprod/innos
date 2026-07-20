# payments/serializers.py

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from core.constants import DEFAULT_CURRENCY, MIN_BALANCE_TOPUP_AMOUNT
from core.validators import validate_phone
from .models import Payment, PaymentProvider
from bookings.models import Booking
from accounts.models import Tariff


class PaymentProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentProvider
        fields = ['id', 'name', 'slug', 'is_active', 'is_default',
                  'commission_percent', 'commission_fixed', 'handler_class', 'payment_link_ttl_minutes']


class PaymentSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField(read_only=True)
    booking = serializers.PrimaryKeyRelatedField(read_only=True)
    tariff = serializers.PrimaryKeyRelatedField(read_only=True)
    provider = PaymentProviderSerializer(read_only=True)
    applied_commission = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'user', 'booking', 'tariff', 'provider', 'applied_commission',
            'amount', 'commission', 'amount_after_commission',
            'price_adjustment_type', 'price_adjustment_value', 'base_amount',
            'refund_penalty_amount', 'refund_provider_fee_amount', 'refund_amount',
            'payment_type', 'status', 'external_id', 'external_status',
            'payment_url', 'payment_token', 'customer_email',
            'customer_name', 'customer_phone', 'metadata',
            'created_at', 'updated_at', 'paid_at'
        ]


class PaymentCreateSerializer(serializers.ModelSerializer):
    booking_id = serializers.PrimaryKeyRelatedField(
        source='booking',
        queryset=Booking.objects.all(),
        required=False,
        allow_null=True,
        write_only=True
    )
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
    payment_type = serializers.ChoiceField(choices=Payment.PAYMENT_TYPES, required=True)
    customer_email = serializers.EmailField(required=True)
    customer_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    customer_phone = serializers.CharField(
        max_length=20, required=False, allow_blank=True, validators=[validate_phone]
    )
    metadata = serializers.JSONField(required=False, default=dict)

    class Meta:
        model = Payment
        fields = [
            'booking_id', 'provider_id', 'tariff_id', 'amount', 'payment_type',
            'customer_email', 'customer_name', 'customer_phone', 'metadata'
        ]

    def validate(self, data):
        booking = data.get('booking')
        tariff = data.get('tariff')
        payment_type = data.get('payment_type')

        if payment_type == 'subscription':
            if not tariff:
                raise serializers.ValidationError(
                    {"detail": _("Для оплаты подписки необходимо указать tariff_id")}
                )
            if booking:
                raise serializers.ValidationError(
                    {"detail": _("Нельзя одновременно указывать booking_id и tariff_id")}
                )
            return data

        if payment_type == 'balance' and booking:
            raise serializers.ValidationError(
                {"detail": _("При пополнении баланса нельзя указывать бронирование")}
            )
        if payment_type in ['deposit', 'full'] and not booking:
            raise serializers.ValidationError(
                {"detail": _("Для оплаты бронирования необходимо указать booking_id")}
            )
        if payment_type in ['deposit', 'full'] and booking and booking.is_manual:
            raise serializers.ValidationError({
                "detail": _(
                    "Для ручных броней оплата фиксируется через POST /bookings/{id}/record_manual_payment/, "
                    "а не через этот эндпоинт — деньги по ручной брони не проходят через сервис/эквайринг"
                )
            })
        if payment_type != 'subscription' and not data.get('amount'):
            raise serializers.ValidationError({"detail": _("Необходимо указать amount")})

        if payment_type == 'balance':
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

        # Оплата бронирования — в валюте владельца объекта размещения (не
        # платформы). Пополнение баланса (booking не передан) остаётся в
        # валюте платформы (дефолт модели, см. Payment.currency.help_text).
        booking = validated_data.get('booking')
        if booking:
            validated_data['currency'] = booking.unit.user.currency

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