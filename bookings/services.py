# bookings/services.py
"""
Смена статуса брони (подтверждение/отмена) и всё, что связано с расчётом
возврата при отмене — по аналогии с payments/services.py.
"""
from datetime import timedelta
from decimal import Decimal

from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError

from .models import Booking


def get_cancellation_preview(booking) -> dict:
    """
    Полная раскладка «что будет при отмене прямо сейчас».

    Стоимость проживания оплачивается ВСЕГДА напрямую владельцу
    (payment_type=manual — наличные/перевод в обход платформы, см.
    payments.services.record_additional_manual_payment); платформа эти
    деньги не касается вовсе. Отдельно от этого гость мог оплатить
    сервисный сбор платформы (payment_type=service_fee) — единственное, что
    реально проходит через наш эквайринг.

    Штраф за отмену (по правилам тарифа, от total_price) — это исключительно
    про деньги владельца: сколько из уже полученного им напрямую (manual_paid)
    предлагается удержать (owner_settlement_amount — только подсказка,
    владелец сам решает через record_manual_refund, вплоть до 0 или полной
    суммы). К сервисному сбору штраф отношения не имеет и на него не влияет —
    это деньги платформы, а не владельца; сколько было заплачено гостем
    владельцу напрямую платформе не важно вовсе.

    Возврат сервисного сбора решается только условиями давности/срока до
    заезда (service_fee_refund_auto) — независимо от штрафа. Комиссия
    эквайринга при возврате тоже временно не учитывается (бизнес-решение,
    см. Payment.process_refund()) — acquiring_fee_amount всегда 0.

    Возвращает:
    - total_paid / platform_paid / manual_paid — сколько оплачено всего /
      сервисного сбора через эквайринг / проживания напрямую владельцу
    - penalty_amount — штраф за отмену по правилам тарифа (capped по manual_paid)
    - acquiring_fee_amount — комиссия эквайринга (временно всегда 0)
    - refund_via_platform — сколько будет возвращено через эквайринг = весь
      оплаченный сервисный сбор целиком (сама сумма, а не гарантия, что
      возврат реально запустится — см. service_fee_refund_auto)
    - service_fee_refund_auto — если SERVICE_FEE_AUTO_REFUND_ENABLED=False,
      всегда False (обе проверки ниже целиком пропускаются). Иначе — True в
      двух случаях:
      1) с момента оплаты последнего service_fee-платежа прошло МЕНЬШЕ
         SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT суток — "период на
         подумать": возврат сразу, дистанция до заезда не проверяется
         вовсе (платёж совсем свежий, гость почти сразу передумал —
         никаких конфликтов вокруг заезда ещё не могло возникнуть);
      2) иначе (платёж уже не свежий, либо service_fee-платежей/paid_at
         вовсе нет) — обычное правило: до заезда должно быть больше
         SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN дней.
      Если True — refund_via_platform возвращается автоматически при
      отмене (см. cancel_booking). Иначе — автовозврат не запускается вовсе
      (без письма в поддержку); владелец при необходимости сам инициирует
      возврат через POST /payments/{id}/refund/.
    - owner_settlement_amount — сколько владелец должен вернуть гостю САМ
    """
    from django.utils import timezone
    from core.constants import (
        SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN, SERVICE_FEE_AUTO_REFUND_ENABLED,
        SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT,
    )
    from core.tz import local_today
    from .utils import calculate_cancellation_penalty

    service_fee_payments = list(
        booking.payments.filter(status='paid', payment_type='service_fee').order_by('created_at')
    )
    platform_paid = sum((p.amount for p in service_fee_payments), Decimal('0'))
    manual_paid = booking.get_manual_paid_amount()
    total_paid = platform_paid + manual_paid

    penalty_amount = Decimal('0')
    if booking.rate_plan_id:
        penalty_amount = min(calculate_cancellation_penalty(booking), manual_paid)

    owner_settlement_amount = max(manual_paid - penalty_amount, Decimal('0'))

    # Комиссия эквайринга временно не учитывается (см. Payment.process_refund()) —
    # сервисный сбор возвращается целиком, штраф его не касается вовсе.
    acquiring_fee_amount = Decimal('0')
    refund_via_platform = platform_paid

    # Дата "сегодня" — в часовом поясе объекта размещения (см.
    # core.tz.local_today), не в UTC и не в глобальном TIME_ZONE: у отеля
    # может быть свой часовой пояс, отличный и от сервера, и от владельца.
    days_until_checkin = (booking.check_in - local_today(booking.unit.get_effective('timezone'))).days
    last_service_fee_paid_at = max((p.paid_at for p in service_fee_payments if p.paid_at), default=None)
    days_since_last_payment = (
        (timezone.now() - last_service_fee_paid_at).days if last_service_fee_paid_at else None
    )
    if not SERVICE_FEE_AUTO_REFUND_ENABLED:
        service_fee_refund_auto = False
    elif days_since_last_payment is not None and days_since_last_payment < SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT:
        service_fee_refund_auto = True
    else:
        service_fee_refund_auto = days_until_checkin > SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN

    return {
        'total_paid': total_paid, 'platform_paid': platform_paid, 'manual_paid': manual_paid,
        'penalty_amount': penalty_amount, 'acquiring_fee_amount': acquiring_fee_amount,
        'refund_via_platform': refund_via_platform, 'service_fee_refund_auto': service_fee_refund_auto,
        'owner_settlement_amount': owner_settlement_amount,
    }


def assert_booking_editable(booking):
    """
    Правки владельца недопустимы в двух независимых случаях (это ОБЩАЯ
    точка проверки для add_guest/remove_guest/add_service/remove_service/
    perform_update — confirm/cancel имеют свои особые правила, см. ниже):

    - awaiting_payment — ждём ответа провайдера по уже запущенному платежу
      (временная блокировка, снимается сама, когда придёт webhook или
      сработает expire_unpaid_bookings — правка брони в это окно создала бы
      рассинхронизацию с уже запущенным платежом).
    - source='channel' — содержимое и статус такой брони определяются
      каналом продаж (Яндекс.Путешествия и т.п., см.
      sales_channels.webhooks), а не нами: правки на платформе не должны
      расходиться с тем, что фактически происходит в канале.
    """
    if booking.status == 'awaiting_payment':
        raise ValidationError({
            'detail': _('Бронь ожидает ответа от платёжного провайдера — изменить её нельзя')
        })
    if booking.source == 'channel':
        raise ValidationError({
            'detail': _('Бронь оформлена через канал продаж — редактирование на платформе недоступно')
        })


COMPLETED_BOOKING_OWNER_EDITABLE_FIELDS = {'comment'}


def assert_booking_not_completed_for_owner(booking, user, changed_fields=None):
    """
    Завершённую бронь владелец/менеджер редактировать не может (состав
    гостей, услуги, поля самой брони) — только суперпользователь. Отдельная
    от assert_booking_editable точка проверки (та не различает superuser),
    вызывается ТАМИ ЖЕ, где и она, кроме record_manual_payment/
    record_manual_refund — фиксация оффлайн-оплаты/возврата после выезда
    гостя остаётся обычной бухгалтерской операцией, а не правкой брони, и
    total_price при этом не меняет.

    changed_fields (только для perform_update — остальные вызывающие места
    его не передают, там правка всегда конкретное действие целиком, не
    набор полей) — если ВСЕ изменяемые поля входят в
    COMPLETED_BOOKING_OWNER_EDITABLE_FIELDS ({'comment'}), владельцу
    разрешаем: комментарий — заметка для внутреннего использования, не
    влияет ни на total_price, ни на что-либо ещё, что мог бы задеть уже
    начисленный долг.

    Смысл ограничения: BookingViewSet.check_out/complete_past_bookings
    начисляют ServiceFeeDebt от total_price РОВНО в момент завершения (см.
    payments.services.accrue_manual_booking_service_fee_debt) — если бы
    завершённую бронь можно было потом менять, этот снэпшот стал бы
    неверным. Правка гостевых данных для сверки/МВД (Guest.* через
    GuestViewSet) сюда не относится — та не завязана на конкретную бронь и
    остаётся доступна всегда.
    """
    if booking.status != 'completed' or user.is_superuser:
        return
    if changed_fields is not None and set(changed_fields) <= COMPLETED_BOOKING_OWNER_EDITABLE_FIELDS:
        return
    raise ValidationError({
        'detail': _('Бронь завершена — редактирование недоступно (только суперпользователю)')
    })


def confirm_booking(booking):
    """
    Переход pending → confirmed. Из любого другого статуса — ошибка.

    awaiting_payment НЕ допущен: этот статус означает, что деньги обязаны
    пройти через провайдера (rate_plan.guarantee_type=prepayment) — пока не
    пришёл ответ провайдера (webhook: paid → confirmed автоматически,
    failed/canceled → авто-отмена) или не истёк таймаут
    (bookings.services.expire_unpaid_bookings), владелец не должен вручную
    подтверждать такую бронь — иначе возможна гонка: платёж провайдера
    может прийти уже после того, как владелец «подтвердил на доверии».

    source='channel' тоже НЕ допущен — статус такой брони меняется только
    входящим вебхуком канала продаж (см. sales_channels.webhooks), не
    вручную владельцем.
    """
    if booking.status == 'awaiting_payment':
        raise ValidationError({
            'detail': _('Бронь ожидает ответа от платёжного провайдера — подтвердить вручную нельзя')
        })
    if booking.source == 'channel':
        raise ValidationError({
            'detail': _('Бронь оформлена через канал продаж — статус меняется автоматически, подтвердить вручную нельзя')
        })
    if booking.status != 'pending':
        raise ValidationError({
            'detail': _('Нельзя подтвердить бронь в статусе «%(status)s»') % {
                'status': booking.get_status_display(),
            }
        })
    booking.status = 'confirmed'
    booking.save()
    return booking


def cancel_booking(booking, reason='owner', comment=None):
    """
    Переход awaiting_payment/pending/confirmed → canceled. Из любого другого статуса — ошибка.
    reason — Booking.CANCELLATION_REASON_CHOICES: 'owner' (по умолчанию,
    ручная отмена владельцем/менеджером), 'expired' (expire_unpaid_bookings —
    таймаут провайдера), 'payment_failed' (вебхук провайдера сообщил о
    неуспехе платежа).

    comment — необязательная заметка владельца/менеджера (Booking.cancellation_comment),
    передаётся только при ручной отмене (BookingViewSet.cancel); автоматические
    вызовы (expired/payment_failed) её не передают — оно и не нужно, там причина
    и так системная.

    ВАЖНО: сам сервис не запрещает отмену из awaiting_payment — это статус
    "ожидает ответа провайдера", и отменять его умеет только СИСТЕМА
    (expire_unpaid_bookings/вебхук неуспеха), не владелец вручную — иначе
    возможна гонка: платёж может успешно пройти уже после отмены. Запрет
    именно на РУЧНУЮ (owner-инициированную) отмену — на уровне
    BookingViewSet.cancel (там reason='owner' и статус awaiting_payment
    отклоняются ДО вызова этой функции), а не здесь.

    Если по брони есть оплаченный сервисный сбор (payment_type=service_fee —
    единственное, что реально проходит через наш эквайринг) — автоматический
    возврат запускается, ТОЛЬКО если до заезда осталось больше
    SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN дней (preview['service_fee_refund_auto']).
    Иначе (отмена слишком близко к заезду) автовозврат не запускается вовсе —
    письмо в поддержку НЕ отправляется (было раньше, убрали — слишком частый
    случай, чтобы заводить письмо на каждый); владелец при необходимости сам
    инициирует возврат через POST /payments/{id}/refund/. Если оплаченных
    сервисных сборов нет вовсе (обычная ситуация для is_manual=True и для
    броней без активной комиссии платформы на момент оформления) —
    возвращает пустой список, ничего не делая.

    При переходе в canceled также снэпшотится
    booking.owner_settlement_amount_at_cancellation = preview['owner_settlement_amount'] —
    сколько владелец ДОЛЖЕН БЫЛ вернуть по правилам тарифа именно на этот
    момент (не пересчитывается впоследствии, см. докстринг поля).

    Возвращает (booking, preview, refunded_payments).
    """
    if booking.status not in ('awaiting_payment', 'pending', 'confirmed'):
        raise ValidationError({
            'detail': _('Нельзя отменить бронь в статусе «%(status)s»') % {
                'status': booking.get_status_display(),
            }
        })

    preview = get_cancellation_preview(booking)

    booking.status = 'canceled'
    booking.cancellation_reason = reason
    if comment:
        booking.cancellation_comment = comment
    # Снэпшот на момент реальной отмены — живой пересчёт постфактум (дни до
    # заезда и т.п. уже не те) дал бы неверную цифру, тот же принцип, что и
    # у guarantee_notice при создании брони (см. Booking.
    # owner_settlement_amount_at_cancellation).
    booking.owner_settlement_amount_at_cancellation = preview['owner_settlement_amount']
    booking.save()

    # Долг по сервисному сбору (ServiceFeeDebt) начисляется только при
    # завершении брони (completed) — а отменить можно только из
    # awaiting_payment/pending/confirmed (см. проверку выше), т.е. долга по
    # этой брони ещё физически не может существовать. Сторнировать нечего.

    if preview['service_fee_refund_auto']:
        refunded_payments = _refund_service_fee_payments(booking)
    else:
        refunded_payments = []

    return booking, preview, refunded_payments


def request_channel_booking_cancellation(booking, comment=None):
    """
    Владелец запрашивает отмену брони source='channel' (гость обратился к
    нему напрямую по своим контактам). Своего API для синхронной отмены на
    стороне канала продаж ещё нет, поэтому вместо реальной отмены (её
    статус меняется только вебхуком канала либо суперпользователем вручную,
    см. BookingViewSet.cancel) — только фиксируется факт запроса и уходит
    письмо в поддержку на ручную обработку (оформить возврат в самом
    канале, затем отменить бронь здесь).

    Идемпотентно: повторный вызов на уже запрошенной брони письмо повторно
    не шлёт, просто возвращает уже сохранённый cancellation_requested_at —
    чтобы повторные клики владельца не заваливали почту поддержки дублями.

    Возвращает (booking, is_new_request).
    """
    if booking.status not in ('pending', 'confirmed'):
        raise ValidationError({
            'detail': _('Нельзя запросить отмену брони в статусе «%(status)s»') % {
                'status': booking.get_status_display(),
            }
        })

    if booking.cancellation_requested_at:
        return booking, False

    from django.utils import timezone
    booking.cancellation_requested_at = timezone.now()
    booking.save(update_fields=['cancellation_requested_at'])

    from .notifications import notify_support_channel_cancellation_requested
    notify_support_channel_cancellation_requested(booking, comment=comment)

    return booking, True


def expire_unpaid_bookings(now=None):
    """
    Отменяет awaiting_payment брони, для которых истёк таймаут оплаты —
    PaymentProvider.payment_link_ttl_minutes у провайдера последнего
    незавершённого платежа брони (Payment.status in created/pending), либо,
    если платёж ещё не создавался вовсе (гость не дошёл даже до шага
    оплаты), — у активного провайдера по умолчанию, отсчитывая от
    booking.created_at. Если нет ни платежа, ни дефолтного провайдера —
    бронь не трогаем (не знаем таймаут).

    Отмена идёт через cancel_booking(reason='expired') — тот же путь, что и
    ручная отмена (авто-возврат уже внесённой частичной оплаты, если она
    всё же есть). Зависшие Payment(created/pending) по отменённой брони
    переводятся в status=canceled, чтобы не мешать повторной попытке
    оплаты, если бронь будет создана заново. Гостю отправляется письмо.

    Возвращает список отменённых броней.
    """
    from django.utils import timezone
    from payments.models import Payment, PaymentProvider
    from .notifications import notify_guest_booking_payment_expired

    now = now or timezone.now()
    default_provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()

    expired = []
    candidates = Booking.objects.filter(status='awaiting_payment').prefetch_related('payments__provider')
    for booking in candidates:
        pending_payments = [
            p for p in booking.payments.all()
            if p.payment_type == 'service_fee' and p.status in ('created', 'pending')
        ]
        latest_payment = max(pending_payments, key=lambda p: p.created_at, default=None)

        if latest_payment and latest_payment.provider_id:
            ttl_minutes = latest_payment.provider.payment_link_ttl_minutes
            reference = latest_payment.created_at
        elif default_provider:
            ttl_minutes = default_provider.payment_link_ttl_minutes
            reference = booking.created_at
        else:
            continue

        if now < reference + timedelta(minutes=ttl_minutes):
            continue

        cancel_booking(booking, reason='expired')
        for payment in pending_payments:
            payment.status = 'canceled'
            payment.save(update_fields=['status'])
        notify_guest_booking_payment_expired(booking)
        expired.append(booking)

    return expired


def _refund_service_fee_payments(booking):
    """
    Возвращает гостю все оплаченные service_fee-платежи брони целиком (штраф
    за отмену тарифа их не касается — см. get_cancellation_preview). Пустой
    список платежей (обычная ситуация для is_manual=True и для броней без
    активной комиссии платформы на момент оформления) — просто ничего не делает.
    """
    payments = list(
        booking.payments.filter(status='paid', payment_type='service_fee').order_by('created_at')
    )
    for payment in payments:
        payment.process_refund()
    return payments


def record_manual_refund(booking, amount=None, at_cancellation=False):
    """
    Фиксирует возврат гостю по деньгам, полученным владельцем НАПРЯМУЮ
    (payment_type=manual, включая депозит по guarantee_notice) — только
    бухгалтерская пометка (Payment.refunded_amount), платформа никакие
    реальные деньги не переводит и не проверяет, вернул ли владелец их
    реально: наличные/перевод — целиком вне сервиса, так же, как их
    получение (record_manual_booking_payment/record_additional_manual_payment).

    Типичный сценарий — отмена брони: гость оплатил владельцу напрямую,
    владелец решает, сколько вернуть, по своей же политике аннуляции
    тарифа (или на своё усмотрение) — три варианта:
    - amount не передан — сумма из get_cancellation_preview(booking)
      ['owner_settlement_amount'] (тот же расчёт, что уже показан
      владельцу в превью отмены: получено напрямую минус штраф по
      правилам тарифа);
    - amount=0 — ничего не возвращать (весь остаток компенсация штрафа);
    - amount=manual_paid (или любое значение между) — простить штраф
      полностью или частично, на усмотрение владельца.

    Не привязано к статусу canceled — применимо и к брони, которая ещё не
    отменена (например, гостю вернули часть денег из-за уменьшения цены
    при редактировании, см. Booking.get_overpaid_amount, — тот же эндпоинт
    используется фронтом и для отдельной кнопки «оформить возврат» на
    странице брони вне отмены).

    На каждом затронутом платеже проставляется refunded_at (когда именно
    зафиксирован возврат — для истории по датам, без отдельной
    записи-платежа на ту же сумму). Если refunded_amount в итоге покрыл
    payment.amount целиком — статус платежа переключается в 'refunded'
    (как и при возврате через POST /payments/{id}/refund/, см.
    Payment.process_refund) — для единообразия. Частичный возврат статус
    не трогает, остаётся 'paid'.

    at_cancellation=True — вызывающий код явно утверждает, что это возврат
    именно в рамках аннуляции брони (см. cancel_booking) — тогда amount
    дополнительно снэпшотится в booking.manual_refund_amount_at_cancellation,
    по тому же принципу, что и owner_settlement_amount_at_cancellation (не
    пересчитывается позже). При at_cancellation=False (по умолчанию — вызов
    из отдельной кнопки «оформить возврат» на странице брони, вне отмены)
    это поле не трогается вообще, даже если оно уже было заполнено раньше:
    Booking.get_manual_refunded_amount() агрегирует Payment.refunded_amount
    по ВСЕМ manual-платежам независимо от причины возврата и для отображения
    "возвращено при отмене" не годится — этот снэпшот существует именно
    чтобы их различать.
    """
    if booking.status == 'awaiting_payment':
        raise ValidationError({
            'detail': _('Бронь ожидает ответа от платёжного провайдера — отметить возврат нельзя')
        })

    manual_paid = booking.get_manual_paid_amount()
    if manual_paid <= 0:
        raise ValidationError({'detail': _('По этой брони нет оплат напрямую владельцу')})

    if amount is None:
        preview = get_cancellation_preview(booking)
        amount = preview['owner_settlement_amount']
    elif amount < 0:
        raise ValidationError({'detail': _('Сумма не может быть отрицательной')})
    elif amount > manual_paid:
        raise ValidationError({
            'detail': _('Сумма превышает уже полученное от гостя напрямую (%(amount)s)') % {'amount': manual_paid}
        })

    from django.utils import timezone

    remaining = amount
    for payment in booking.payments.filter(payment_type='manual', status='paid').order_by('created_at'):
        if remaining <= 0:
            break
        available = payment.amount - payment.refunded_amount
        if available <= 0:
            continue
        take = min(available, remaining)
        payment.refunded_amount += take
        payment.refunded_at = timezone.now()
        update_fields = ['refunded_amount', 'refunded_at']
        # Платёж покрыт возвратом целиком — статус переключаем на refunded,
        # как и при возврате через POST /payments/{id}/refund/ (Payment.
        # process_refund) — единообразие. Частичный возврат статус не
        # трогает: часть денег по этому платежу всё ещё у владельца, status
        # остаётся 'paid', а полную картину показывает refunded_amount.
        if payment.refunded_amount >= payment.amount:
            payment.status = 'refunded'
            update_fields.append('status')
        payment.save(update_fields=update_fields)
        remaining -= take

    if at_cancellation:
        booking.manual_refund_amount_at_cancellation = amount
        booking.save(update_fields=['manual_refund_amount_at_cancellation'])

    return amount
