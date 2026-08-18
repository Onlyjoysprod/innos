# payments/services.py
"""
Общая логика создания платежей, переиспользуемая:
- в PaymentCreateSerializer (POST /api/payments/)
- в TariffViewSet.subscribe (POST /api/tariffs/{id}/subscribe/)
- в автопродлении (accounts/management/commands/check_subscriptions.py)
- в публичном виджете бронирования (widget/views.py) — гость оплачивает
  сервисный сбор платформы без авторизации, но плательщик в Payment всё
  равно владелец (см. create_booking_service_fee_payment — стоимость самого
  проживания платформа не касается вовсе, только сбор за использование сервиса)
"""
from django.utils.translation import gettext_lazy as _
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
    пустой, если тариф подходит. Покрывает ВСЕ ограничения TariffPlan —
    если добавляется новый max_* туда, сюда нужно добавить парную проверку
    (см. feedback_thorough_restriction_inventory-style напоминание: раньше
    здесь не хватало max_sales_channels/max_widgets — понижение тарифа с
    превышением по ним проходило бы без ошибки).
    """
    from django.db.models import Q
    from hotels.models import Hotel
    from units.models import Unit
    from services.models import Service
    from sales_channels.models import ChannelConnection
    from widget.models import Widget
    from email_templates.models import EmailTemplate
    from rateplans.models import RatePlan

    violations = {}

    hotel_count = Hotel.objects.filter(user=user).count()
    if hotel_count > tariff.max_hotels:
        violations['hotels'] = _('У вас %(count)s отел(ей), тариф "%(tariff)s" поддерживает максимум %(max)s') % {
            'count': hotel_count, 'tariff': tariff.name, 'max': tariff.max_hotels,
        }

    unit_count = Unit.objects.filter(Q(hotel__user=user) | Q(owner=user)).count()
    if unit_count > tariff.max_units:
        violations['units'] = _(
            'У вас %(count)s бронируемых единиц, тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': unit_count, 'tariff': tariff.name, 'max': tariff.max_units}

    service_count = Service.objects.filter(user=user).count()
    if service_count > tariff.max_services:
        violations['services'] = _('У вас %(count)s услуг, тариф "%(tariff)s" поддерживает максимум %(max)s') % {
            'count': service_count, 'tariff': tariff.name, 'max': tariff.max_services,
        }

    manager_count = user.staff_members.filter(role='manager').count()
    if manager_count > tariff.max_managers:
        violations['managers'] = _(
            'У вас %(count)s менеджер(ов), тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': manager_count, 'tariff': tariff.name, 'max': tariff.max_managers}

    channel_count = ChannelConnection.objects.filter(user=user).count()
    if channel_count > tariff.max_sales_channels:
        violations['sales_channels'] = _(
            'У вас %(count)s подключений каналов продаж, тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': channel_count, 'tariff': tariff.name, 'max': tariff.max_sales_channels}

    widget_count = Widget.objects.filter(user=user).count()
    if widget_count > tariff.max_widgets:
        violations['widgets'] = _(
            'У вас %(count)s виджетов, тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': widget_count, 'tariff': tariff.name, 'max': tariff.max_widgets}

    template_count = EmailTemplate.objects.filter(user=user).count()
    if template_count > tariff.max_email_templates:
        violations['email_templates'] = _(
            'У вас %(count)s email-шаблонов, тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': template_count, 'tariff': tariff.name, 'max': tariff.max_email_templates}

    rate_plan_count = RatePlan.objects.filter(owner=user).count()
    if rate_plan_count > tariff.max_rate_plans:
        violations['rate_plans'] = _(
            'У вас %(count)s тарифных планов, тариф "%(tariff)s" поддерживает максимум %(max)s'
        ) % {'count': rate_plan_count, 'tariff': tariff.name, 'max': tariff.max_rate_plans}

    return violations


def create_subscription_payment(user, tariff, provider=None):
    """
    Создаёт платёж за подписку на тариф и инициирует его у провайдера.
    Общая точка входа для ручной оплаты (subscribe) и автопродления
    (accounts/management/commands/check_subscriptions.py).

    Идемпотентно по отношению к уже существующему неоплаченному платежу:
    - за тот же тариф — просто возвращает его же (например, пользователь
      потерял ссылку на оплату и повторно нажал "оформить подписку");
    - за другой тариф — молча отменяет старый зависший платёж и оформляет
      новый. Ручной отмены через API для subscription-платежей больше нет
      (см. PaymentViewSet.cancel) — плательщик и инициатор смены тарифа тут
      всегда один и тот же владелец, гонки с чужими деньгами (как у
      service_fee, где платит посторонний гость) не бывает: оформление
      нового тарифа и есть его явный отказ от прежней попытки оплаты.

    Если провайдер не задан явно и на балансе пользователя достаточно
    средств — платёж автоматически проводится через провайдера «Баланс»
    (без внешнего эквайринга и без ссылки на оплату). Вызывающий код может
    принудительно указать конкретный provider, чтобы обойти это поведение.
    """
    from .models import Payment, PaymentProvider
    from .handlers import get_handler

    # Пробный тариф назначается ровно двумя путями — один раз при регистрации
    # (accounts.serializers.RegisterSerializer) либо вручную суперпользователем
    # через админку (Tariff.save() гарантирует единственность is_trial=True).
    # Через платёж/подписку он не оформляется никогда — иначе владелец,
    # переключившийся на платный тариф, мог бы "откатиться" на пробный снова
    # через тот же API. Проверка именно здесь, а не только в вызывающем
    # TariffViewSet.subscribe — единая точка входа для ЛЮБОГО будущего
    # вызывающего кода (автопродление уже физически не может передать сюда
    # пробный тариф, т.к. с него самого нельзя включить auto_renew, но это не
    # повод пропускать проверку на уровне сервиса).
    if tariff.is_trial:
        raise ValidationError({
            'detail': _('Пробный тариф нельзя оформить через подписку — назначается только при регистрации')
        })

    existing = get_pending_subscription_payment(user)
    if existing:
        if existing.tariff_id == tariff.id:
            return existing
        existing.status = 'canceled'
        existing.save(update_fields=['status'])

    violations = get_tariff_limit_violations(user, tariff)
    if violations:
        raise ValidationError({
            'detail': _(
                'Тариф "%(tariff)s" не подходит: текущее количество объектов превышает его лимиты.'
            ) % {'tariff': tariff.name},
            'limits_exceeded': violations,
        })

    if not provider and user.balance >= tariff.price:
        provider = get_balance_provider()

    if not provider:
        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            raise ValidationError({'detail': _('Нет активного провайдера по умолчанию')})

    payment = Payment.objects.create(
        user=user,
        tariff=tariff,
        provider=provider,
        amount=tariff.price,
        # Тариф платформы всегда в валюте владельца, не тихий дефолт модели
        # (Payment.currency default='RUB') — сейчас платформа одновалютная,
        # но так это не разъедется незаметно, если появится вторая валюта.
        currency=user.currency,
        payment_type='subscription',
        customer_email=user.email,
        # Плательщик тут — сам владелец аккаунта (оплата тарифа платформе
        # напрямую, не через гостя) — customer_name не приходит с фронта для
        # этого флоу (нет формы для его ввода), поэтому подставляем сами,
        # чтобы в списке платежей не было пусто.
        customer_name=user.get_full_name() or user.company_name or user.username,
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


def record_manual_booking_payment(booking, payment_type='full'):
    """
    Ручная бронь — гость платит владельцу напрямую, деньги мимо сервиса не
    проходят. Создаём учётный Payment (payment_type='manual', status='paid')
    для ЛЮБОЙ ручной брони — чтобы скидка/наценка и итоговая цена были
    видны в отчётности. Комиссия платформы здесь и всегда 0 — платформа
    вообще не участвует в деньгах за проживание, ни в каком виде (см.
    обсуждение архитектуры оплаты — единственный доход платформы это
    сервисный сбор, get_booking_service_fee_amount).

    payment_type='full' (по умолчанию) — сумма равна total_price, как и
    раньше. payment_type='deposit' — сумма считается по гарантии тарифа
    (RatePlan.calculate_guarantee_amount); требует rate_plan с
    guarantee_type=prepayment — эта же проверка уже сделана на уровне
    BookingSerializer.validate(), но дублируется здесь на случай прямого
    вызова в обход сериализатора.

    Баланс здесь не трогаем и не будем: баланс используется только для
    оплаты тарифа платформы. Взаиморасчёт по комиссии с ручных броней
    ведётся вручную, по договору с конкретным владельцем (не
    автоматизирован) — здесь всё только фиксируется в Payment для
    последующей отчётности.
    """
    if payment_type == 'deposit':
        if not (booking.rate_plan_id and booking.rate_plan.guarantee_type == 'prepayment'):
            raise ValidationError({
                'detail': _('У выбранного тарифа не настроена предоплата — доступна только полная оплата')
            })
        amount = booking.rate_plan.calculate_guarantee_amount(
            booking.unit, booking.check_in, booking.total_price
        )
    else:
        amount = booking.total_price

    return _create_manual_payment(booking, amount)


def record_additional_manual_payment(booking, amount=None):
    """
    Фиксирует дополнительную оффлайн-оплату по уже существующей брони —
    например, гость доплатил остаток после внесённой предоплаты (или после
    брони вовсе без оплаты, guarantee_type=none). amount по умолчанию — весь
    текущий остаток (booking.get_amount_due()); можно передать частичную
    сумму — закрывать долг полностью за один раз не обязательно. Не
    привязано к is_manual — применимо к доплате по любой брони, если
    владелец получил деньги напрямую, мимо обычного платёжного потока.

    Запрещено для awaiting_payment: бронь ждёт ответа провайдера, и владелец
    не должен вручную отмечать её оплаченной, пока не пришёл реальный
    результат (иначе можно "закрыть" остаток вручную, а потом провайдер
    всё равно проведёт настоящий платёж — задвоение).
    """
    if booking.status == 'awaiting_payment':
        raise ValidationError({
            'detail': _('Бронь ожидает ответа от платёжного провайдера — отметить оплату вручную нельзя')
        })
    amount_due = booking.get_amount_due()
    if amount_due <= 0:
        raise ValidationError({'detail': _('Бронь уже полностью оплачена')})
    if amount is None:
        amount = amount_due
    elif amount <= 0:
        raise ValidationError({'detail': _('Сумма должна быть положительной')})
    elif amount > amount_due:
        raise ValidationError({
            'detail': _('Сумма превышает остаток к оплате (%(amount_due)s)') % {'amount_due': amount_due}
        })

    return _create_manual_payment(booking, amount)


def _create_manual_payment(booking, amount):
    """Общая часть record_manual_booking_payment/record_additional_manual_payment — создание Payment-строки."""
    from django.utils import timezone
    from .models import Payment

    owner = booking.unit.user
    booking_guest = booking.booking_guests.filter(is_main=True).select_related('guest').first() or \
        booking.booking_guests.select_related('guest').first()
    guest = booking_guest.guest if booking_guest else None

    base_amount = None
    if booking.rate_plan_id:
        from bookings.utils import calculate_price_for_period, get_booking_guest_composition
        adults_count, child_ages = get_booking_guest_composition(booking)
        base_amount = calculate_price_for_period(
            booking.rate_plan, booking.unit, booking.check_in, booking.check_out,
            adults_count=adults_count or 1, child_ages=child_ages,
        )

    payment = Payment(
        user=owner,
        booking=booking,
        amount=amount,
        currency=booking.currency,
        price_adjustment_type=booking.price_adjustment_type,
        price_adjustment_value=booking.price_adjustment_value,
        base_amount=base_amount,
        payment_type='manual',
        status='paid',
        customer_email=guest.email if guest else '',
        customer_name=guest.get_full_name() if guest else '',
        customer_phone=guest.phone if guest else '',
        paid_at=timezone.now(),
    )
    # Стоимость проживания платформа не касается вовсе — комиссию с неё не
    # берёт (ни в каком виде, ни сейчас, ни в отчёт "на будущее"): весь
    # доход платформы — только сервисный сбор, см. get_booking_service_fee_amount.
    from decimal import Decimal
    payment.commission = Decimal('0')
    payment.amount_after_commission = payment.amount
    payment.save()
    return payment


def apply_payment_status_update(payment, status):
    """
    Применяет статус, полученный от провайдера — общая точка для двух
    источников:
    - реального вебхука провайдера (payments.webhooks.payment_webhook);
    - тестовой страницы-эмулятора (payments.views_public.TestPaymentPageView),
      которая играет роль провайдера синхронно, без реального похода наружу,
      но должна обновлять платёж/бронь абсолютно так же, как настоящий вебхук.

    Вынесено отдельно, чтобы эти два пути не разошлись логикой (отмена
    awaiting_payment брони при неудачной оплате, уведомления и т.п.).
    """
    payment.external_status = status
    if status == 'paid':
        payment.mark_as_paid()  # вызовет смену статуса и обновление баланса/бронирования
    elif status in ('failed', 'canceled'):
        payment.status = status
        payment.save()
        # Бронь ждала именно этого платежа (awaiting_payment) — раз он не
        # прошёл, освобождаем даты сразу, не дожидаясь TTL
        # (expire_unpaid_bookings). Если бронь уже не в awaiting_payment
        # (например, подтвердилась другим платежом) — не трогаем.
        if payment.booking_id and payment.booking.status == 'awaiting_payment':
            from bookings.services import cancel_booking
            from bookings.notifications import notify_guest_booking_payment_failed
            cancel_booking(payment.booking, reason='payment_failed')
            notify_guest_booking_payment_failed(payment.booking)
    elif status == 'refunded':
        payment.status = status
        payment.save()
    else:
        # Если статус неизвестный, просто сохраняем external_status
        payment.save()


def get_booking_service_fee_amount(owner, total_price):
    """
    Сумма сервисного сбора платформы за бронирование — единственное, что мы
    вообще берём через свой эквайринг (см. обсуждение: почему платформа не
    должна становиться получателем денег за само проживание). Считается от
    PlatformCommission владельца (не от тарифа/RatePlan.guarantee_* — те
    остаются только для сайзинга РУЧНЫХ платежей, см.
    record_manual_booking_payment). Комиссия не задана/неактивна — сбор 0
    (см. bookings-side: бронь тогда сразу pending, шаг оплаты не нужен).
    """
    from decimal import Decimal, ROUND_HALF_UP

    if not (owner.platform_commission_id and owner.platform_commission.is_active):
        return Decimal('0')
    amount = owner.platform_commission.calculate_commission(total_price)
    return max(amount, Decimal('0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def create_booking_service_fee_payment(booking, provider=None):
    """
    Создаёт платёж за сервисный сбор платформы по брони, оформленной гостем
    через публичный виджет. Это ЕДИНСТВЕННЫЙ вид платежа, который реально
    проходит через наш эквайринг — стоимость проживания гость платит
    владельцу напрямую, мимо платформы (см. get_booking_service_fee_amount).
    Плательщик в Payment.user — владелец объекта размещения, как и у
    остальных платежей; customer_* поля — контакты гостя. Идемпотентно:
    повторный вызов для той же брони возвращает уже существующий
    незавершённый платёж.

    Никакого return_url на вход не принимает и не хранит: виджет
    встраивается на произвольные сторонние сайты, а платёжная страница
    провайдера (сейчас — payments.views_public.TestPaymentPageView, в
    будущем — хостинг-страница реального эквайринга вроде Т-Банка) не может
    и не должна знать, куда возвращать гостя — её вообще нельзя показать во
    фрейме (X-Frame-Options), она открывается отдельным окном/вкладкой.
    Фронт открывает payment.payment_url через window.open и сам узнаёт
    результат поллингом статуса брони (см. widget.views.WidgetBookingPayView).
    """
    from .models import Payment, PaymentProvider
    from .handlers import get_handler

    existing = Payment.objects.filter(
        booking=booking, payment_type='service_fee', status__in=['created', 'pending']
    ).first()
    if existing:
        return existing

    fee_amount = get_booking_service_fee_amount(booking.unit.user, booking.total_price)
    if fee_amount <= 0:
        raise ValidationError({'detail': _('Для этой брони сервисный сбор не требуется')})

    if not provider:
        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            raise ValidationError({'detail': _('Нет активного провайдера по умолчанию')})

    booking_guest = booking.booking_guests.filter(is_main=True).select_related('guest').first() or \
        booking.booking_guests.select_related('guest').first()
    guest = booking_guest.guest if booking_guest else None

    payment = Payment.objects.create(
        user=booking.unit.user,
        booking=booking,
        provider=provider,
        amount=fee_amount,
        currency=booking.currency,
        payment_type='service_fee',
        customer_email=guest.email if guest else '',
        customer_name=guest.get_full_name() if guest else '',
        customer_phone=guest.phone if guest else '',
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
