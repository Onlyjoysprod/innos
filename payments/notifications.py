# payments/notifications.py
"""Письма поддержке по платежам — по тому же паттерну, что и bookings/notifications.py."""

from django.conf import settings
from django.core.mail import send_mail


def notify_support_service_fee_refund_requested(payment):
    """
    Владелец запросил возврат сервисного сбора по уже отменённой брони (см.
    PaymentViewSet.request_refund) — реальный возврат через провайдера
    владельцу недоступен вообще, поэтому это только письмо в поддержку на
    ручную обработку (решение и сам возврат — только там).
    """
    from core.constants import SUPPORT_EMAIL

    booking = payment.booking
    booking_line = (
        f'Бронь {booking.booking_number}, заезд {booking.check_in.isoformat()}.\n'
        if booking else ''
    )
    send_mail(
        subject=f'Запрос на возврат сервисного сбора — платёж #{payment.id}',
        message=(
            f'Владелец запросил возврат сервисного сбора по отменённой брони.\n\n'
            f'{booking_line}'
            f'Payment ID: {payment.id}.\n'
            f'Сумма: {payment.amount} {payment.currency}.\n'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=SUPPORT_EMAIL,
        fail_silently=True,
    )
