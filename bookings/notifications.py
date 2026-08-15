# bookings/notifications.py
"""
Письма гостям о статусе их бронирования — только контактному гостю
(BookingGuest.is_main), не всем гостям брони. Одно унифицированное HTML+
plain-text письмо (bookings/templates/bookings/email/booking_summary.*) на
все события — различаются только subject/status_label сверху, остальное
содержимое (состав брони, гости, деньги, фото юнита, блок email-шаблона,
футер с реквизитами владельца) собирается одинаково через
_build_email_context(). send_mail/EmailMultiAlternatives всегда с
fail_silently=True (тот же паттерн, что уже используется для писем
владельцу в accounts/views.py) — отсутствие настроенного SMTP не должно
ронять основной запрос. Параллельно идут in-app уведомления владельцу/
менеджерам через notifications.services — независимый канал.

auto_send_guest_emails (Booking) гасит 5 автоматических писем ниже
(_send_auto_booking_email) — не влияет на notify_guest_booking_summary()
(кнопка «Отправить бронь гостю», bookings.views.BookingViewSet.send_guest_email),
которая шлёт то же письмо всегда.
"""

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, send_mail
from django.template.loader import render_to_string


def _guest_email(booking):
    """
    Только контактный гость (BookingGuest.is_main) — не все гости брони.
    Тот же источник, что и у payments.services (get_booking_service_fee_amount/
    create_booking_service_fee_payment): booking_guests.filter(is_main=True).
    """
    bg = booking.booking_guests.filter(is_main=True).select_related('guest').first()
    return bg.guest.email if bg and bg.guest_id and bg.guest.email else None


def _place_name(booking):
    unit = booking.unit
    if unit.hotel_id:
        return f'{unit.hotel.name} — {unit.name}'
    return unit.name


def _unit_main_image_url(unit):
    """Главное фото юнита (с учётом общих фото категории) — фиксированная часть письма, не шаблон."""
    upload = unit.get_effective_uploads().filter(is_main=True, media_type='image').first()
    if not upload:
        return None
    return f'{settings.BASE_URL}{upload.file.url}'


def _active_email_template_block(owner):
    from email_templates.models import EmailTemplate

    return EmailTemplate.objects.filter(
        user=owner, template_type='booking_email', is_active=True
    ).first()


def _build_email_context(booking, subject, status_label):
    unit = booking.unit
    owner = unit.user

    guests = []
    for bg in booking.booking_guests.select_related('guest').all():
        if bg.guest_id:
            guests.append({'name': bg.guest.get_full_name(), 'child_age': None})
        else:
            guests.append({'name': None, 'child_age': bg.child_age})

    return {
        'subject': subject,
        'status_label': status_label,
        'booking': booking,
        'place_name': _place_name(booking),
        'hotel_name': unit.hotel.name if unit.hotel_id else None,
        'unit_image_url': _unit_main_image_url(unit),
        'guests': guests,
        'total_price': booking.total_price,
        'currency': booking.currency,
        'paid_amount': booking.get_paid_amount() + booking.get_service_fee_paid_amount(),
        'amount_due': booking.get_amount_due(),
        'owner': owner,
        'template_block': _active_email_template_block(owner),
    }


def _send_unified_booking_email(booking, subject, status_label):
    """Шлёт унифицированное письмо ВСЕГДА (без проверки auto_send_guest_emails) — см. модуль docstring."""
    email = _guest_email(booking)
    if not email:
        return
    context = _build_email_context(booking, subject, status_label)
    text_body = render_to_string('bookings/email/booking_summary.txt', context)
    html_body = render_to_string('bookings/email/booking_summary.html', context)
    msg = EmailMultiAlternatives(subject, text_body, settings.DEFAULT_FROM_EMAIL, [email])
    msg.attach_alternative(html_body, 'text/html')
    msg.send(fail_silently=True)


def _send_auto_booking_email(booking, subject, status_label):
    if not booking.auto_send_guest_emails:
        return
    _send_unified_booking_email(booking, subject, status_label)


def notify_guest_booking_created(booking):
    _send_auto_booking_email(booking, 'Бронирование создано', 'Создано и ожидает подтверждения')


def notify_guest_booking_confirmed(booking):
    _send_auto_booking_email(booking, 'Бронирование подтверждено', 'Подтверждено')


def notify_guest_booking_canceled(booking):
    _send_auto_booking_email(booking, 'Бронирование отменено', 'Отменено')


def notify_guest_booking_payment_expired(booking):
    _send_auto_booking_email(
        booking, 'Бронирование отменено — оплата не поступила',
        'Отменено автоматически — оплата не поступила в отведённое время',
    )


def notify_guest_booking_payment_failed(booking):
    _send_auto_booking_email(
        booking, 'Бронирование отменено — платёж не прошёл',
        'Отменено автоматически — платёж не был завершён (отклонён провайдером)',
    )


def notify_guest_booking_summary(booking):
    """Кнопка «Отправить бронь гостю» (POST /bookings/{id}/send_guest_email/) — игнорирует auto_send_guest_emails."""
    _send_unified_booking_email(
        booking, f'Информация о бронировании {booking.booking_number}', booking.get_status_display(),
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
