# bookings/notifications.py
"""
Письма гостям о статусе их бронирования. Тот же паттерн, что уже
используется для писем владельцу в accounts/views.py: обычный send_mail с
fail_silently=True — отсутствие настроенного SMTP (сейчас email-backend
консольный) не должно ронять основной запрос.
"""

from django.conf import settings
from django.core.mail import send_mail


def _guest_emails(booking):
    return [
        bg.guest.email
        for bg in booking.booking_guests.select_related('guest').all()
        if bg.guest.email
    ]


def _place_name(booking):
    unit = booking.unit
    if unit.hotel_id:
        return f'{unit.hotel.name} — {unit.name}'
    return unit.name


def _send_booking_email(booking, subject, verb):
    emails = _guest_emails(booking)
    if not emails:
        return
    place = _place_name(booking)
    message = (
        f'Бронирование «{place}» с {booking.check_in.isoformat()} по '
        f'{booking.check_out.isoformat()} {verb}.'
    )
    send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=emails,
        fail_silently=True,
    )


def notify_guest_booking_created(booking):
    _send_booking_email(booking, 'Бронирование создано', 'создано и ожидает подтверждения')


def notify_guest_booking_confirmed(booking):
    _send_booking_email(booking, 'Бронирование подтверждено', 'подтверждено')


def notify_guest_booking_canceled(booking):
    _send_booking_email(booking, 'Бронирование отменено', 'отменено')
