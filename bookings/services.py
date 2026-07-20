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

    Бронь может быть оплачена двумя путями: через сервис (Payment с
    payment_type in deposit/full, деньги реально у нас на счету через
    эквайринг) и напрямую владельцу (payment_type=manual — наличные/перевод
    в обход сервиса, см. payments.services.record_additional_manual_payment).
    Штраф за отмену сначала «съедает» ручную часть (она и так у владельца на
    руках, для её учёта не нужна реальная транзакция), остаток штрафа — уже
    платёжную часть через сервис. На то, что в итоге возвращается через
    сервис, дополнительно накладывается невозвратная комиссия эквайринга
    (PaymentProvider.commission_percent/commission_fixed — та же, что и при
    списании) — её не получает ни гость, ни владелец, это издержка транзакции.

    Возвращает:
    - total_paid / platform_paid / manual_paid — сколько оплачено всего /
      через сервис / напрямую владельцу
    - penalty_amount — штраф за отмену по правилам тарифа (capped по total_paid)
    - acquiring_fee_amount — сколько потеряется на комиссии эквайринга
    - refund_via_platform — сколько будет возвращено АВТОМАТИЧЕСКИ через эквайринг
    - owner_settlement_amount — сколько владелец должен вернуть гостю САМ
    - penalty_on_platform — служебное поле для cancel_booking(), не для фронта
    """
    from .utils import calculate_cancellation_penalty

    platform_payments = list(
        booking.payments.filter(status='paid', payment_type__in=['deposit', 'full']).order_by('created_at')
    )
    platform_paid = sum((p.amount for p in platform_payments), Decimal('0'))
    manual_paid = booking.get_manual_paid_amount()
    total_paid = platform_paid + manual_paid

    penalty_amount = Decimal('0')
    if booking.rate_plan_id:
        penalty_amount = min(calculate_cancellation_penalty(booking), total_paid)

    owner_settlement_amount = max(manual_paid - penalty_amount, Decimal('0'))
    penalty_on_platform = max(penalty_amount - manual_paid, Decimal('0'))

    # Тот же порядок платежей и та же формула, что и в реальном
    # _refund_platform_payments()/Payment.process_refund() — preview 1-в-1
    # совпадает с тем, что случится при реальной отмене.
    remaining_penalty = penalty_on_platform
    acquiring_fee_amount = Decimal('0')
    refund_via_platform = Decimal('0')
    for payment in platform_payments:
        payment_penalty = min(remaining_penalty, payment.amount)
        remaining_penalty -= payment_penalty
        fee = Decimal('0')
        if payment.provider_id:
            fee = payment.amount * (payment.provider.commission_percent / 100) + payment.provider.commission_fixed
        fee = min(fee, max(payment.amount - payment_penalty, Decimal('0')))
        acquiring_fee_amount += fee
        refund_via_platform += max(payment.amount - payment_penalty - fee, Decimal('0'))

    return {
        'total_paid': total_paid, 'platform_paid': platform_paid, 'manual_paid': manual_paid,
        'penalty_amount': penalty_amount, 'acquiring_fee_amount': acquiring_fee_amount,
        'refund_via_platform': refund_via_platform, 'owner_settlement_amount': owner_settlement_amount,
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


def cancel_booking(booking, reason='owner'):
    """
    Переход awaiting_payment/pending/confirmed → canceled. Из любого другого статуса — ошибка.
    reason — Booking.CANCELLATION_REASON_CHOICES: 'owner' (по умолчанию,
    ручная отмена владельцем/менеджером), 'expired' (expire_unpaid_bookings —
    таймаут провайдера), 'payment_failed' (вебхук провайдера сообщил о
    неуспехе платежа).

    ВАЖНО: сам сервис не запрещает отмену из awaiting_payment — это статус
    "ожидает ответа провайдера", и отменять его умеет только СИСТЕМА
    (expire_unpaid_bookings/вебхук неуспеха), не владелец вручную — иначе
    возможна гонка: платёж может успешно пройти уже после отмены. Запрет
    именно на РУЧНУЮ (owner-инициированную) отмену — на уровне
    BookingViewSet.cancel (там reason='owner' и статус awaiting_payment
    отклоняются ДО вызова этой функции), а не здесь.

    Если бронь не ручная (is_manual=False) — сразу запускает автоматический
    возврат через существующую заглушку эквайринга (payments.handlers,
    тот же механизм, что и у ручного POST /payments/{id}/refund/) по всем её
    платежам через сервис, на сумму preview['refund_via_platform'].
    Ручные брони (is_manual=True) никогда не запускают автовозврат — там
    деньги не проходили через сервис, взаиморасчёт полностью на владельце.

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
    booking.save()

    refunded_payments = []
    if not booking.is_manual:
        refunded_payments = _refund_platform_payments(booking, preview['penalty_on_platform'])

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
            if p.payment_type in ('deposit', 'full') and p.status in ('created', 'pending')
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


def _refund_platform_payments(booking, penalty_on_platform):
    """
    Распределяет penalty_on_platform по платежам booking.payments
    (payment_type in deposit/full, status=paid), по порядку created_at — тот
    же порядок и та же логика распределения, что и в get_cancellation_preview
    выше. На каждый платёж — своя доля штрафа, передаётся в
    Payment.process_refund(penalty_amount=...) явно, чтобы штраф не
    пересчитывался (и не задваивался) на каждый платёж по отдельности.
    Комиссию эквайринга process_refund() считает сам.
    """
    payments = list(
        booking.payments.filter(status='paid', payment_type__in=['deposit', 'full']).order_by('created_at')
    )
    remaining_penalty = penalty_on_platform
    refunded = []
    for payment in payments:
        payment_penalty = min(remaining_penalty, payment.amount)
        remaining_penalty -= payment_penalty
        payment.process_refund(penalty_amount=payment_penalty)
        refunded.append(payment)
    return refunded
