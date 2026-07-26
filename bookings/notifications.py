# bookings/notifications.py
"""
Письма гостям о статусе их бронирования (тот же паттерн, что уже
используется для писем владельцу в accounts/views.py: обычный send_mail с
fail_silently=True — отсутствие настроенного SMTP не должно ронять основной
запрос) плюс параллельные in-app уведомления владельцу/менеджерам через
notifications.services — независимые каналы, один не подменяет другой.
"""

from django.conf import settings
from django.core.mail import send_mail


def _guest_emails(booking):
    return [
        bg.guest.email
        for bg in booking.booking_guests.select_related('guest').all()
        # Гость-ребёнок (child_age задан) может быть без своего профиля
        # (guest=None) — email/уведомления собираются только по "настоящим"
        # гостям-контактам.
        if bg.guest_id and bg.guest.email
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


def notify_guest_booking_payment_expired(booking):
    _send_booking_email(
        booking, 'Бронирование отменено — оплата не поступила',
        'отменено автоматически, так как оплата не поступила в отведённое время',
    )


def notify_guest_booking_payment_failed(booking):
    _send_booking_email(
        booking, 'Бронирование отменено — платёж не прошёл',
        'отменено автоматически, так как платёж не был завершён (отклонён провайдером)',
    )


def notify_support_service_fee_refund_needed(booking, refund_amount):
    """
    Автовозврат сервисного сбора не запускается (см.
    bookings.services.cancel_booking/get_cancellation_preview) — платёж уже
    не свежий (иначе сработал бы "период на подумать" и возврат прошёл бы
    сразу), а до заезда осталось меньше SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN
    дней — письмо в поддержку с суммой к возврату, чтобы обработать вручную.
    """
    from core.constants import SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN, SUPPORT_EMAIL

    place = _place_name(booking)
    send_mail(
        subject=f'Требуется ручной возврат сервисного сбора — бронь {booking.booking_number}',
        message=(
            f'Бронь {booking.booking_number} («{place}», заезд {booking.check_in.isoformat()}) отменена '
            f'менее чем за {SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN} дней до заезда — автоматический '
            f'возврат сервисного сбора не запущен.\n\n'
            f'Сумма к возврату: {refund_amount} {booking.unit.user.currency}.\n'
            f'Booking ID: {booking.id}.'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=SUPPORT_EMAIL,
        fail_silently=True,
    )


def notify_support_channel_cancellation_requested(booking, comment=None):
    """
    Владелец запросил отмену брони source='channel' (см.
    bookings.services.request_channel_booking_cancellation) — своего API
    для синхронной отмены на стороне канала продаж ещё нет, письмо в
    поддержку на ручную обработку: оформить возврат в самом канале, затем
    отменить бронь здесь (суперпользователь, см. BookingViewSet.cancel).
    """
    from core.constants import SUPPORT_EMAIL

    place = _place_name(booking)
    comment_block = f'\nКомментарий владельца: {comment}\n' if comment else ''
    send_mail(
        subject=f'Запрос на отмену брони из канала продаж — {booking.booking_number}',
        message=(
            f'Бронь {booking.booking_number} («{place}», заезд {booking.check_in.isoformat()}) — '
            f'источник: канал продаж. Владелец запросил отмену.\n'
            f'{comment_block}\n'
            f'Booking ID: {booking.id}.'
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=SUPPORT_EMAIL,
        fail_silently=True,
    )


def _notify_owner_booking_event(booking, event_type, verb):
    from notifications.services import notify_unit_stakeholders

    place = _place_name(booking)
    title = f'Бронь «{place}»: {verb}'
    body = (
        f'{booking.check_in.isoformat()} — {booking.check_out.isoformat()}, '
        f'{booking.guests_count} гостей.'
    )
    notify_unit_stakeholders(
        booking.unit, 'booking', event_type, title, body,
        data={'booking_id': booking.id, 'unit_id': booking.unit_id},
    )


def notify_owner_booking_created(booking):
    _notify_owner_booking_event(booking, 'booking_created', 'создана')


def notify_owner_booking_confirmed(booking):
    _notify_owner_booking_event(booking, 'booking_confirmed', 'подтверждена')


def notify_owner_booking_canceled(booking):
    _notify_owner_booking_event(booking, 'booking_canceled', 'отменена')
