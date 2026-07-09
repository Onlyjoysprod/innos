# payments/services.py
"""
Общая логика создания платежей, переиспользуемая:
- в PaymentCreateSerializer (POST /api/payments/)
- в TariffViewSet.subscribe (POST /api/tariffs/{id}/subscribe/)
- в будущем автопродлении (accounts/management/commands/check_subscriptions.py)
"""
from rest_framework.exceptions import ValidationError


def get_pending_subscription_payment(user):
    """Незавершённый (created/pending) платёж пользователя за подписку, если есть."""
    from .models import Payment
    return Payment.objects.filter(
        user=user, payment_type='subscription', status__in=['created', 'pending']
    ).first()


def get_tariff_limit_violations(user, tariff):
    """
    Проверяет, укладывается ли текущее количество объектов пользователя
    в лимиты указанного тарифа. Возвращает dict {ресурс: сообщение} —
    пустой, если тариф подходит.
    """
    from hotels.models import Hotel, Room
    from apartments.models import Apartment
    from services.models import Service

    violations = {}

    hotel_count = Hotel.objects.filter(user=user).count()
    if hotel_count > tariff.max_hotels:
        violations['hotels'] = (
            f'У вас {hotel_count} отел(ей), тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_hotels}'
        )

    apartment_count = Apartment.objects.filter(user=user).count()
    if apartment_count > tariff.max_apartments:
        violations['apartments'] = (
            f'У вас {apartment_count} апартаментов, тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_apartments}'
        )

    room_count = Room.objects.filter(hotel__user=user).count()
    if room_count > tariff.max_rooms:
        violations['rooms'] = (
            f'У вас {room_count} номеров, тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_rooms}'
        )

    service_count = Service.objects.filter(user=user).count()
    if service_count > tariff.max_services:
        violations['services'] = (
            f'У вас {service_count} услуг, тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_services}'
        )

    return violations


def create_subscription_payment(user, tariff, provider=None):
    """
    Создаёт платёж за подписку на тариф и инициирует его у провайдера
    (сейчас — TestPaymentHandler-заглушка). Общая точка входа для
    ручной оплаты (subscribe) и будущего автопродления.

    Идемпотентно по отношению к уже существующему неоплаченному платежу:
    - за тот же тариф — просто возвращает его же (например, пользователь
      потерял ссылку на оплату и повторно нажал "оформить подписку");
    - за другой тариф — отклоняет с указанием, что сначала нужно отменить
      старый платёж через POST /api/payments/{id}/cancel/.
    """
    from .models import Payment, PaymentProvider
    from .handlers import get_handler

    existing = get_pending_subscription_payment(user)
    if existing:
        if existing.tariff_id == tariff.id:
            return existing
        raise ValidationError({
            'detail': f'У вас уже есть неоплаченный платёж (id={existing.id}) за тариф '
                      f'"{existing.tariff.name if existing.tariff else "—"}". Отмените его через '
                      f'POST /api/payments/{existing.id}/cancel/, чтобы оформить другой тариф.',
            'existing_payment_id': existing.id,
        })

    violations = get_tariff_limit_violations(user, tariff)
    if violations:
        raise ValidationError({
            'detail': f'Тариф "{tariff.name}" не подходит: текущее количество объектов превышает его лимиты.',
            'limits_exceeded': violations,
        })

    if not provider:
        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            raise ValidationError({'detail': 'Нет активного провайдера по умолчанию'})

    payment = Payment.objects.create(
        user=user,
        tariff=tariff,
        provider=provider,
        amount=tariff.price,
        payment_type='subscription',
        customer_email=user.email,
        status='created',
    )
    payment.calculate_commission()
    payment.save()

    handler = get_handler(provider)
    result = handler.create_payment(payment)

    payment.external_id = result['external_id']
    payment.payment_url = result['payment_url']
    payment.external_status = result['external_status']
    payment.status = 'pending'
    payment.save()

    return payment
