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
    реально проходит через наш эквайринг. Штраф за отмену (по правилам
    тарифа, от total_price) сначала «съедает» оплату проживания (она и так
    у владельца на руках, для её учёта не нужна реальная транзакция),
    остаток штрафа, если он больше уже оплаченного проживания, — уже
    сервисный сбор. На то, что в итоге возвращается через эквайринг,
    дополнительно накладывается невозвратная комиссия эквайринга
    (PaymentProvider.commission_percent/commission_fixed — та же, что и при
    списании) — её не получает ни гость, ни владелец, это издержка транзакции.

    Возвращает:
    - total_paid / platform_paid / manual_paid — сколько оплачено всего /
      сервисного сбора через эквайринг / проживания напрямую владельцу
    - penalty_amount — штраф за отмену по правилам тарифа (capped по total_paid)
    - acquiring_fee_amount — сколько потеряется на комиссии эквайринга
    - refund_via_platform — сколько БУДЕТ ГОТОВО к возврату через эквайринг
      (сама сумма, а не гарантия, что возврат реально запустится — см.
      service_fee_refund_auto)
    - service_fee_refund_auto — True, если до заезда осталось больше
      SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN дней: тогда refund_via_platform
      возвращается автоматически при отмене (см. cancel_booking). Иначе —
      автовозврат не запускается (слишком близко к заезду), владельцу нужно
      обратиться в поддержку — см. notify_support_service_fee_refund_needed.
    - owner_settlement_amount — сколько владелец должен вернуть гостю САМ
    - penalty_on_platform — служебное поле для cancel_booking(), не для фронта
    """
    from django.utils import timezone
    from core.constants import SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN
    from .utils import calculate_cancellation_penalty

    service_fee_payments = list(
        booking.payments.filter(status='paid', payment_type='service_fee').order_by('created_at')
    )
    platform_paid = sum((p.amount for p in service_fee_payments), Decimal('0'))
    manual_paid = booking.get_manual_paid_amount()
    total_paid = platform_paid + manual_paid

    penalty_amount = Decimal('0')
    if booking.rate_plan_id:
        penalty_amount = min(calculate_cancellation_penalty(booking), total_paid)

    owner_settlement_amount = max(manual_paid - penalty_amount, Decimal('0'))
    penalty_on_platform = max(penalty_amount - manual_paid, Decimal('0'))

    # Тот же порядок платежей и та же формула, что и в реальном
    # _refund_service_fee_payments()/Payment.process_refund() — preview 1-в-1
    # совпадает с тем, что случится при реальной отмене.
    remaining_penalty = penalty_on_platform
    acquiring_fee_amount = Decimal('0')
    refund_via_platform = Decimal('0')
    for payment in service_fee_payments:
        payment_penalty = min(remaining_penalty, payment.amount)
        remaining_penalty -= payment_penalty
        fee = Decimal('0')
        if payment.provider_id:
            fee = payment.amount * (payment.provider.commission_percent / 100) + payment.provider.commission_fixed
        fee = min(fee, max(payment.amount - payment_penalty, Decimal('0')))
        acquiring_fee_amount += fee
        refund_via_platform += max(payment.amount - payment_penalty - fee, Decimal('0'))

    days_until_checkin = (booking.check_in - timezone.now().date()).days
    service_fee_refund_auto = days_until_checkin > SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN

    return {
        'total_paid': total_paid, 'platform_paid': platform_paid, 'manual_paid': manual_paid,
        'penalty_amount': penalty_amount, 'acquiring_fee_amount': acquiring_fee_amount,
        'refund_via_platform': refund_via_platform, 'service_fee_refund_auto': service_fee_refund_auto,
        'owner_settlement_amount': owner_settlement_amount,
        'penalty_on_platform': penalty_on_platform,
    }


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
    """
    if booking.status == 'awaiting_payment':
        raise ValidationError({
            'detail': _('Бронь ожидает ответа от платёжного провайдера — подтвердить вручную нельзя')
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
    отправляется письмо в поддержку (см. notify_support_service_fee_refund_needed),
    возврат обрабатывается вручную. Если оплаченных сервисных сборов нет
    вовсе (обычная ситуация для is_manual=True и для броней без активной
    комиссии платформы на момент оформления) — возвращает пустой список,
    ничего не делая и не отправляя писем.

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
    booking.save()

    if preview['service_fee_refund_auto']:
        refunded_payments = _refund_service_fee_payments(booking, preview['penalty_on_platform'])
    else:
        refunded_payments = []
        if preview['refund_via_platform'] > 0:
            from .notifications import notify_support_service_fee_refund_needed
            notify_support_service_fee_refund_needed(booking, preview['refund_via_platform'])

    return booking, preview, refunded_payments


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


def _refund_service_fee_payments(booking, penalty_on_platform):
    """
    Распределяет penalty_on_platform по платежам booking.payments
    (payment_type=service_fee, status=paid), по порядку created_at — тот
    же порядок и та же логика распределения, что и в get_cancellation_preview
    выше. На каждый платёж — своя доля штрафа, передаётся в
    Payment.process_refund(penalty_amount=...) явно, чтобы штраф не
    пересчитывался (и не задваивался) на каждый платёж по отдельности.
    Комиссию эквайринга process_refund() считает сам. Пустой список платежей
    (обычная ситуация для is_manual=True и для броней без активной комиссии
    платформы на момент оформления) — просто ничего не делает.
    """
    payments = list(
        booking.payments.filter(status='paid', payment_type='service_fee').order_by('created_at')
    )
    remaining_penalty = penalty_on_platform
    refunded = []
    for payment in payments:
        payment_penalty = min(remaining_penalty, payment.amount)
        remaining_penalty -= payment_penalty
        payment.process_refund(penalty_amount=payment_penalty)
        refunded.append(payment)
    return refunded


def record_manual_refund(booking, amount=None):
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
    при редактировании, см. Booking.get_overpaid_amount).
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

    remaining = amount
    for payment in booking.payments.filter(payment_type='manual', status='paid').order_by('created_at'):
        if remaining <= 0:
            break
        available = payment.amount - payment.refunded_amount
        if available <= 0:
            continue
        take = min(available, remaining)
        payment.refunded_amount += take
        payment.save(update_fields=['refunded_amount'])
        remaining -= take

    return amount
