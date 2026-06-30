# payments/serializers.py

from rest_framework import serializers
from .models import Payment, PaymentProvider
from bookings.models import Booking


class PaymentProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentProvider
        fields = ['id', 'name', 'slug', 'is_active', 'is_default',
                  'commission_percent', 'commission_fixed', 'handler_class']


class PaymentSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField(read_only=True)
    booking = serializers.PrimaryKeyRelatedField(read_only=True)
    provider = PaymentProviderSerializer(read_only=True)
    applied_commission = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'user', 'booking', 'provider', 'applied_commission',
            'amount', 'commission', 'amount_after_commission',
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
        allow_null=True
    )
    provider_id = serializers.PrimaryKeyRelatedField(
        source='provider',
        queryset=PaymentProvider.objects.filter(is_active=True),
        required=False,
        allow_null=True
    )
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, required=True)
    payment_type = serializers.ChoiceField(choices=Payment.PAYMENT_TYPES, required=True)
    customer_email = serializers.EmailField(required=True)

    class Meta:
        model = Payment
        fields = [
            'booking_id', 'provider_id', 'amount', 'payment_type',
            'customer_email', 'customer_name', 'customer_phone', 'metadata'
        ]

    def validate(self, data):
        # Проверка: для пополнения баланса бронирование не указывается
        if data['payment_type'] == 'balance' and data.get('booking'):
            raise serializers.ValidationError(
                "При пополнении баланса нельзя указывать бронирование"
            )
        if data['payment_type'] in ['deposit', 'full'] and not data.get('booking'):
            raise serializers.ValidationError(
                "Для оплаты бронирования необходимо указать booking_id"
            )
        return data

    def create(self, validated_data):
        request = self.context['request']
        validated_data['user'] = request.user

        # Если провайдер не указан, берём дефолтный
        if not validated_data.get('provider'):
            provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
            if not provider:
                raise serializers.ValidationError("Нет активного провайдера по умолчанию")
            validated_data['provider'] = provider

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