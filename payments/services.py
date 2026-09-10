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


def get_tariff_debt_provider():
    """Псевдо-провайдер «Тариф в долг» (payments.handlers.TariffDebtHandler), если засеян."""
    from .models import PaymentProvider
    return PaymentProvider.objects.filter(slug='tariff_debt', is_active=True).first()


def get_owner_addon_total(owner):
    """
    Сумма доп. услуг тарифа, активных у владельца прямо сейчас — прибавляется
    к цене тарифа при каждой покупке/продлении (create_subscription_payment).
    Услуга без настроенной цены для ТЕКУЩЕГО тарифа владельца (см.
    accounts.models.TariffAddonPrice) в сумму не попадает — считается
    недоступной на этом тарифе (см. activate_tariff_addon).
    """
    from decimal import Decimal
    from accounts.models import TariffAddonPrice

    if not owner.tariff_id:
        return Decimal('0')
    active_addon_ids = owner.tariff_addons.filter(deactivated_at__isnull=True).values_list('addon_id', flat=True)
    if not active_addon_ids:
        return Decimal('0')
    prices = TariffAddonPrice.objects.filter(
        tariff=owner.tariff, addon_id__in=list(active_addon_ids)
    ).values_list('price', flat=True)
    return sum(prices, Decimal('0'))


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


def create_subscription_payment(user, tariff, provider=None, is_auto_renew=False):
    """
    Создаёт платёж за подписку на тариф и инициирует его у провайдера.
    Общая точка входа для ручной оплаты (subscribe) и автопродления
    (accounts/management/commands/check_subscriptions.py, is_auto_renew=True).

    Идемпотентно по отношению к уже существующему неоплаченному платежу:
    - за тот же тариф — просто возвращает его же (например, пользователь
      потерял ссылку на оплату и повторно нажал "оформить подписку");
    - за другой тариф — молча отменяет старый зависший платёж и оформляет
      новый. Ручной отмены через API для subscription-платежей больше нет
      (см. PaymentViewSet.cancel) — плательщик и инициатор смены тарифа тут
      всегда один и тот же владелец, гонки с чужими деньгами (как у
      service_fee, где платит посторонний гость) не бывает: оформление
      нового тарифа и есть его явный отказ от прежней попытки оплаты.

    Сумма платежа — цена тарифа ПЛЮС доп. услуги, активные у владельца
    прямо сейчас (get_owner_addon_total).

    Способ оплаты:
    - is_auto_renew=True — всегда гибрид «баланс, потом остаток в долг»:
      списывается что можно с баланса (без ухода в минус), остаток —
      TariffDebt. Без проверки лимита долга на входе (проверка/отключение
      auto_renew — постфактум, в check_subscriptions.py).
    - provider не передан явно — как раньше: баланс, если хватает
      полностью (без долга), иначе — провайдер по умолчанию.
    - provider явно = «Баланс», но баланса не хватает на полную сумму —
      отклоняется (частичная оплата с баланса при покупке тарифа больше не
      предусмотрена — для этого есть отдельная опция «в долг» ниже).
    - provider явно = «Тариф в долг» — самостоятельная опция (не только
      при нехватке баланса), доступна, только если текущий совокупный долг
      + сумма платежа не превысит лимит долга тарифа.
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

    total_amount = tariff.price + get_owner_addon_total(user)
    metadata = {}

    if is_auto_renew:
        from decimal import Decimal

        if not user.credit_enabled:
            # Кредит выключен — поведение как до перехода на долги: только
            # баланс, целиком, иначе платёж не создаётся вовсе (проверяющий
            # код — check_subscriptions.py — сам уведомляет владельца об
            # этой конкретной причине, отличая её от прочих ValidationError).
            if user.balance >= total_amount:
                provider = get_balance_provider()
            else:
                raise ValidationError({
                    'detail': _('Недостаточно средств на балансе для автопродления')
                })
        else:
            from_balance = min(max(user.balance, Decimal('0')), total_amount)
            debt_amount = total_amount - from_balance
            if debt_amount <= 0:
                provider = get_balance_provider()
            else:
                provider = get_tariff_debt_provider()
                if from_balance > 0:
                    metadata['from_balance'] = str(from_balance)
        # Автопродление НИКОГДА не должно уйти на реального внешнего
        # провайдера (нет сохранённых платёжных данных владельца) — если
        # нужный псевдо-провайдер не засеян/не активен, явная ошибка, а не
        # тихий откат на дефолтный внешний провайдер (см. `if not provider`
        # ниже — он рассчитан на случай ручного subscribe, не автопродления).
        if not provider:
            raise ValidationError({
                'detail': _('Провайдер для автопродления не настроен (balance/tariff_debt)')
            })
    elif provider is None:
        if user.balance >= total_amount:
            provider = get_balance_provider()
        # иначе — не выбираем ничего, ниже отработает дефолтный внешний провайдер
    elif provider.slug == 'balance' and user.balance < total_amount:
        raise ValidationError({
            'detail': _('Средств на балансе недостаточно для полной оплаты этим способом — '
                        'оформите через другого провайдера, пополните баланс или выберите оплату в долг')
        })
    elif provider.slug == 'tariff_debt':
        if not user.credit_enabled:
            raise ValidationError({'detail': _('Оплата в долг недоступна — кредит не включён')})
        outstanding = get_total_outstanding_debt(user)
        limit = abs(tariff.negative_balance_limit)
        if outstanding + total_amount > limit:
            raise ValidationError({
                'detail': _('Оформление тарифа в долг недоступно — будет превышен лимит задолженности')
            })

    if not provider:
        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            raise ValidationError({'detail': _('Нет активного провайдера по умолчанию')})

    payment = Payment.objects.create(
        user=user,
        tariff=tariff,
        provider=provider,
        amount=total_amount,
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
        metadata=metadata,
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
        # Баланс/долг: сумма/условия уже проверены, платёж завершается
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


def accrue_manual_booking_service_fee_debt(booking):
    """
    Начисляет долг по сервисному сбору за бронь, созданную вручную — только
    если у владельца включён credit_enabled (эталон правды) И у его
    PlatformCommission включён charge_service_fee_debt_for_manual_bookings
    (доп. условие, само по себе без credit_enabled ничего не даёт).
    Сумма считается от ТЕКУЩЕЙ (финальной) booking.total_price.

    Хуки — ТОЛЬКО в момент перехода брони в completed:
    bookings.views.BookingViewSet.check_out и
    bookings.management.commands.complete_past_bookings — НЕ при создании
    брони. Так сделано намеренно: до завершения бронь ещё можно
    редактировать/переносить (даты, услуги, состав гостей — всё это меняет
    total_price), и пересчитывать уже начисленный долг при каждой такой
    правке было бы сложно и рискованно. Завершённую бронь редактировать
    больше нельзя вообще (кроме суперпользователя — см.
    bookings.services.assert_booking_not_completed_for_owner), поэтому
    total_price на момент вызова этой функции уже финальна навсегда, и долг
    начисляется ровно один раз (переход pending/confirmed → completed
    происходит не более одного раза за жизнь брони — статус после этого
    больше никуда не меняется, отмена завершённой брони невозможна).

    Работает одинаково для броней с rate_plan и без — раньше (при начислении
    на этапе создания) сумма для броней с тарифом почему-то не начислялась;
    начисление от total_price здесь ни от rate_plan, ни от способа его
    расчёта не зависит.

    Зеркалит get_booking_service_fee_amount/create_booking_service_fee_payment
    (гостевой путь — которым при is_manual=True эта функция вообще не
    вызывается: гость уже оплатил сбор реальным платежом, начислять его же
    ещё и в долг было бы задвоением).
    """
    from django.utils import timezone
    from .models import ServiceFeeDebt

    owner = booking.unit.user
    # credit_enabled — эталон правды (accounts.models.User.credit_enabled):
    # выключен у владельца → долг не начисляется НИКОГДА, даже если у
    # PlatformCommission галка стоит — это доп. условие, а не самостоятельный
    # переключатель.
    if not (owner.credit_enabled and owner.platform_commission_id and owner.platform_commission.is_active
            and owner.platform_commission.charge_service_fee_debt_for_manual_bookings):
        return None
    amount = get_booking_service_fee_amount(owner, booking.total_price)
    if amount <= 0:
        return None
    return ServiceFeeDebt.objects.create(
        owner=owner, booking=booking, amount=amount,
        month=timezone.now().date().replace(day=1),
    )


def get_total_outstanding_debt(user):
    """Совокупный непогашенный долг (тарифный + сервисный) — см. accounts.models.User.is_debt_blocked."""
    from django.db.models import Sum
    from .models import TariffDebt, ServiceFeeDebt

    tariff_total = TariffDebt.objects.filter(
        owner=user, settlement__isnull=True
    ).aggregate(s=Sum('amount'))['s'] or 0
    fee_total = ServiceFeeDebt.objects.filter(
        owner=user, settlement__isnull=True, is_reversed=False
    ).aggregate(s=Sum('amount'))['s'] or 0
    return tariff_total + fee_total


def get_monthly_service_fee_total(owner, month):
    """
    Совокупная сумма сервисного сбора владельца за календарный месяц —
    оплаченное гостями (Payment) + начисленное в долг (ServiceFeeDebt),
    НЕЗАВИСИМО от того, погашен ли долг уже (иначе досрочное частичное
    погашение месяца занижало бы будущий подсчёт для бонуса). month — date,
    1-е число месяца.
    """
    from datetime import datetime, timedelta
    from django.db.models import Sum
    from django.utils import timezone
    from .models import Payment, ServiceFeeDebt

    next_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_start = timezone.make_aware(datetime.combine(month, datetime.min.time()))
    month_end = timezone.make_aware(datetime.combine(next_month, datetime.min.time()))
    paid = Payment.objects.filter(
        user=owner, payment_type='service_fee', status='paid',
        paid_at__gte=month_start, paid_at__lt=month_end,
    ).aggregate(s=Sum('amount'))['s'] or 0
    debt = ServiceFeeDebt.objects.filter(
        owner=owner, month=month, is_reversed=False,
    ).aggregate(s=Sum('amount'))['s'] or 0
    return paid + debt


def _resolve_debt_scope(owner, months=None, tariff_debt_ids=None, service_fee_debt_ids=None):
    """
    Выбор позиций долга для погашения: конкретные id (обоих реестров сразу)
    > месяцы (резолвятся в позиции ОБОИХ реестров за эти месяцы) > весь
    непогашенный остаток, если не передано ничего.
    """
    from .models import TariffDebt, ServiceFeeDebt

    tariff_qs = TariffDebt.objects.filter(owner=owner, settlement__isnull=True)
    fee_qs = ServiceFeeDebt.objects.filter(owner=owner, settlement__isnull=True, is_reversed=False)
    if tariff_debt_ids is not None or service_fee_debt_ids is not None:
        tariff_qs = tariff_qs.filter(id__in=tariff_debt_ids or [])
        fee_qs = fee_qs.filter(id__in=service_fee_debt_ids or [])
    elif months:
        tariff_qs = tariff_qs.filter(month__in=months)
        fee_qs = fee_qs.filter(month__in=months)
    return tariff_qs, fee_qs


def compute_debt_settlement_preview(owner, months=None, tariff_debt_ids=None, service_fee_debt_ids=None):
    """
    Считает, во что обойдётся погашение выбранного долга — без побочных
    эффектов. Бонус — только по сервисной части, по месяцам, попавшим в
    выборку (если гасится не весь месяц, а одна позиция — бонус
    применяется пропорционально к тому, что реально в выборке).
    """
    from decimal import Decimal
    from django.db.models import Sum
    from .models import ServiceFeeDebtMonthlyBonus

    tariff_qs, fee_qs = _resolve_debt_scope(owner, months, tariff_debt_ids, service_fee_debt_ids)
    tariff_total = tariff_qs.aggregate(s=Sum('amount'))['s'] or Decimal('0')
    fee_total = fee_qs.aggregate(s=Sum('amount'))['s'] or Decimal('0')

    fee_months = sorted(set(fee_qs.values_list('month', flat=True)))
    month_bonuses = {}
    threshold = owner.tariff.monthly_service_fee_bonus_threshold if owner.tariff_id else None
    if threshold:
        for month in fee_months:
            if ServiceFeeDebtMonthlyBonus.objects.filter(owner=owner, month=month).exists():
                continue
            if get_monthly_service_fee_total(owner, month) >= threshold:
                month_debt = fee_qs.filter(month=month).aggregate(s=Sum('amount'))['s'] or Decimal('0')
                month_bonuses[month] = min(owner.tariff.price, month_debt)
    bonus_total = sum(month_bonuses.values(), Decimal('0'))

    return {
        'tariff_total': tariff_total,
        'fee_total': fee_total,
        'bonus_total': bonus_total,
        'month_bonuses': month_bonuses,
        'payable_amount': tariff_total + fee_total - bonus_total,
        'tariff_debt_ids': list(tariff_qs.values_list('id', flat=True)),
        'service_fee_debt_ids': list(fee_qs.values_list('id', flat=True)),
    }


def apply_debt_settlement(owner, months=None, tariff_debt_ids=None, service_fee_debt_ids=None,
                           settled_via='payment', payment=None, settled_by=None, from_balance_amount=None):
    """
    Финализирует погашение долга — создаёт DebtSettlement, привязывает
    позиции обоих реестров, начисляет бонус (если применим). Общая точка
    для оплаты (Payment._apply_debt_settlement, вызывается с уже
    зафиксированными id — см. create_debt_settlement_payment) и
    суперпользователя (settled_via='superuser_paid'/'superuser_writeoff',
    без Payment — см. соответствующие action во views).
    """
    from decimal import Decimal
    from .models import DebtSettlement, ServiceFeeDebtMonthlyBonus

    preview = compute_debt_settlement_preview(owner, months, tariff_debt_ids, service_fee_debt_ids)
    tariff_qs, fee_qs = _resolve_debt_scope(owner, months, tariff_debt_ids, service_fee_debt_ids)
    if not tariff_qs.exists() and not fee_qs.exists():
        raise ValidationError({'detail': _('Нет непогашенного долга за выбранный период/позиции')})

    settlement = DebtSettlement.objects.create(
        owner=owner,
        tariff_debt_amount=preview['tariff_total'],
        service_fee_debt_amount=preview['fee_total'],
        bonus_amount=preview['bonus_total'],
        from_balance_amount=from_balance_amount or Decimal('0'),
        settled_via=settled_via,
        payment=payment,
        settled_by=settled_by,
    )
    tariff_qs.update(settlement=settlement)
    fee_qs.update(settlement=settlement)
    for month, bonus in preview['month_bonuses'].items():
        ServiceFeeDebtMonthlyBonus.objects.create(owner=owner, month=month, amount=bonus, settlement=settlement)

    return settlement


def create_debt_settlement_payment(owner, months=None, tariff_debt_ids=None, service_fee_debt_ids=None,
                                    provider=None):
    """
    Оплата долга владельцем. Сумма считается сервером (не вводится вручную).
    Гибрид: баланс (если есть) покрывает сколько может, остаток — через
    реального провайдера (или через провайдера «Баланс» синхронно, если
    баланс покрывает всё целиком). Позиции долга фиксируются как id уже
    здесь (в metadata) — apply_debt_settlement при подтверждении платежа
    работает именно с ними, не пересчитывает по месяцу заново (см.
    Payment._apply_debt_settlement).
    """
    from decimal import Decimal
    from .models import Payment, PaymentProvider
    from .handlers import get_handler

    preview = compute_debt_settlement_preview(owner, months, tariff_debt_ids, service_fee_debt_ids)
    payable_amount = preview['payable_amount']
    if payable_amount <= 0:
        raise ValidationError({'detail': _('Нет непогашенного долга к оплате за выбранный период/позиции')})

    metadata = {
        'tariff_debt_ids': preview['tariff_debt_ids'],
        'service_fee_debt_ids': preview['service_fee_debt_ids'],
    }

    from_balance = min(max(owner.balance, Decimal('0')), payable_amount)
    remaining = payable_amount - from_balance

    if remaining <= 0:
        chosen_provider = get_balance_provider()
        if not chosen_provider:
            raise ValidationError({'detail': _('Провайдер «Баланс» не настроен')})
        payment_amount = payable_amount
    else:
        chosen_provider = provider or PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not chosen_provider:
            raise ValidationError({'detail': _('Нет активного провайдера по умолчанию')})
        payment_amount = remaining

    if from_balance > 0:
        metadata['from_balance'] = str(from_balance)

    payment = Payment.objects.create(
        user=owner,
        amount=payment_amount,
        currency=owner.currency,
        payment_type='debt_settlement',
        customer_email=owner.email,
        customer_name=owner.get_full_name() or owner.company_name or owner.username,
        status='created',
        provider=chosen_provider,
        metadata=metadata,
    )
    payment.calculate_commission()
    payment.save()

    handler = get_handler(chosen_provider)
    result = handler.create_payment(payment)
    payment.external_id = result['external_id']
    payment.payment_url = result['payment_url']
    payment.external_status = result['external_status']
    payment.save()

    if result['external_status'] == 'paid':
        payment.mark_as_paid()
    else:
        payment.status = 'pending'
        payment.save()

    return payment


def _validate_addon_activation(owner, addon):
    """
    Общие проверки перед включением доп. услуги — для ОБОИХ способов оплаты
    (в долг через activate_tariff_addon / сразу через
    create_addon_activation_payment). Возвращает цену для текущего тарифа.
    """
    from accounts.models import TariffAddonPrice

    if not owner.tariff_id:
        raise ValidationError({'detail': _('У владельца нет активного тарифа')})
    if not owner.tariff.plan.addons.filter(pk=addon.pk).exists():
        raise ValidationError({'detail': _('Эта услуга недоступна на текущем плане тарифа')})
    try:
        price = TariffAddonPrice.objects.get(tariff=owner.tariff, addon=addon).price
    except TariffAddonPrice.DoesNotExist:
        raise ValidationError({'detail': _('Для текущего тарифа цена этой услуги не настроена')})
    if owner.tariff_addons.filter(addon=addon, deactivated_at__isnull=True).exists():
        raise ValidationError({'detail': _('Эта услуга уже включена')})
    return price


def activate_tariff_addon(owner, addon):
    """
    Включает доп. услугу тарифа «в долг» — сразу начисляет TariffDebt на
    полную месячную стоимость (не пропорционально дню включения). Доступно
    только при owner.credit_enabled (эталон правды долговой системы) —
    иначе см. create_addon_activation_payment (оплата сразу, без долга,
    единственный способ при выключенном кредите).
    """
    from django.utils import timezone
    from accounts.models import UserTariffAddon
    from .models import TariffDebt

    if not owner.credit_enabled:
        raise ValidationError({
            'detail': _('Активация в долг недоступна — кредит не включён. Оплатите включение сразу.')
        })
    price = _validate_addon_activation(owner, addon)

    debt = TariffDebt.objects.create(
        owner=owner, tariff=owner.tariff, addon=addon, amount=price,
        month=timezone.now().date().replace(day=1),
    )
    return UserTariffAddon.objects.create(owner=owner, addon=addon, debt=debt)


def create_addon_activation_payment(owner, addon, provider=None):
    """
    Включает доп. услугу оплатой СРАЗУ (без долга) — провайдер или баланс
    (целиком, если хватает). Доступно НЕЗАВИСИМО от credit_enabled —
    единственный способ включить услугу, когда кредит выключен, и
    альтернатива activate_tariff_addon, когда включён.

    Сама UserTariffAddon создаётся не здесь, а в Payment._activate_addon()
    по факту успешной оплаты (см. Payment.mark_as_paid) — синхронно для
    provider=balance/тестового провайдера, по вебхуку для реального (тогда
    сразу после вызова услуга ЕЩЁ не активна, см. payment.status).
    """
    from .models import Payment, PaymentProvider
    from .handlers import get_handler

    price = _validate_addon_activation(owner, addon)

    if not provider:
        if owner.balance >= price:
            provider = get_balance_provider()
        else:
            provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
            if not provider:
                raise ValidationError({'detail': _('Нет активного провайдера по умолчанию')})

    payment = Payment.objects.create(
        user=owner, amount=price, currency=owner.currency, payment_type='addon_activation',
        customer_email=owner.email,
        customer_name=owner.get_full_name() or owner.company_name or owner.username,
        status='created', provider=provider, metadata={'addon_id': addon.id},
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
        payment.mark_as_paid()
    else:
        payment.status = 'pending'
        payment.save()

    return payment


def preview_deactivate_tariff_addon(user_addon):
    """
    Тот же расчёт, что и deactivate_tariff_addon, но без побочных эффектов —
    для подтверждения на фронте перед реальным отключением.
    Возвращает (outcome, amount): outcome — 'voided' (тот же день, долг
    будет аннулирован) / 'retained' (долг останется) / None (долга не было).
    """
    from django.utils import timezone

    if not user_addon.is_active:
        raise ValidationError({'detail': _('Эта услуга уже отключена')})
    debt = user_addon.debt
    if not debt:
        return None, None
    same_day = user_addon.activated_at.date() == timezone.now().date()
    if same_day and debt.settlement_id is None:
        return 'voided', debt.amount
    return 'retained', debt.amount


def deactivate_tariff_addon(user_addon):
    """
    Отключает доп. услугу. Если отключение происходит в ТОТ ЖЕ календарный
    день, что и включение, и начисленный им долг ещё не погашен — долг
    полностью удаляется (защита от накрутки долга частым переключением).
    Позже — долг остаётся, платите за то, чем пользовались хотя бы часть
    периода. Возвращает (outcome, amount) — см. preview_deactivate_tariff_addon.
    """
    from django.utils import timezone

    outcome, amount = preview_deactivate_tariff_addon(user_addon)
    debt = user_addon.debt
    if outcome == 'voided':
        debt.delete()
        user_addon.debt = None

    user_addon.deactivated_at = timezone.now()
    user_addon.save()
    return outcome, amount
