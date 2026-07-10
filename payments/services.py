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


def get_balance_provider():
    """Псевдо-провайдер «Баланс» (payments.handlers.BalanceHandler), если засеян."""
    from .models import PaymentProvider
    return PaymentProvider.objects.filter(slug='balance', is_active=True).first()


def get_tariff_limit_violations(user, tariff):
    """
    Проверяет, укладывается ли текущее количество объектов пользователя
    в лимиты указанного тарифа. Возвращает dict {ресурс: сообщение} —
    пустой, если тариф подходит.
    """
    from django.db.models import Q
    from hotels.models import Hotel
    from units.models import Unit
    from services.models import Service

    violations = {}

    hotel_count = Hotel.objects.filter(user=user).count()
    if hotel_count > tariff.max_hotels:
        violations['hotels'] = (
            f'У вас {hotel_count} отел(ей), тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_hotels}'
        )

    unit_count = Unit.objects.filter(Q(hotel__user=user) | Q(owner=user)).count()
    if unit_count > tariff.max_units:
        violations['units'] = (
            f'У вас {unit_count} бронируемых единиц, тариф "{tariff.name}" '
            f'поддерживает максимум {tariff.max_units}'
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
    Создаёт платёж за подписку на тариф и инициирует его у провайдера.
    Общая точка входа для ручной оплаты (subscribe) и автопродления
    (accounts/management/commands/check_subscriptions.py).

    Идемпотентно по отношению к уже существующему неоплаченному платежу:
    - за тот же тариф — просто возвращает его же (например, пользователь
      потерял ссылку на оплату и повторно нажал "оформить подписку");
    - за другой тариф — отклоняет с указанием, что сначала нужно отменить
      старый платёж через POST /api/payments/{id}/cancel/.

    Если провайдер не задан явно и на балансе пользователя достаточно
    средств — платёж автоматически проводится через провайдера «Баланс»
    (без внешнего эквайринга и без ссылки на оплату). Вызывающий код может
    принудительно указать конкретный provider, чтобы обойти это поведение.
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

    if not provider and user.balance >= tariff.price:
        provider = get_balance_provider()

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
    payment.save()

    if result['external_status'] == 'paid':
        # Баланс: сумма уже проверена как достаточная, платёж завершается
        # сразу же — ждать вебхука не от кого.
        payment.mark_as_paid()
    else:
        payment.status = 'pending'
        payment.save()

    return payment
