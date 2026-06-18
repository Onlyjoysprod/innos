from datetime import timedelta


def get_price_for_date(room, date):
    """Получить цену номера на конкретную дату"""
    price_obj = room.prices.filter(
        start_date__lte=date,
        end_date__gte=date,
        is_active=True
    ).first()

    if price_obj:
        return price_obj.price
    return room.base_price


def calculate_total_price(room, check_in, check_out):
    """Рассчитать итоговую стоимость проживания за период"""
    total = 0
    current_date = check_in
    while current_date < check_out:
        total += get_price_for_date(room, current_date)
        current_date += timedelta(days=1)
    return total


def is_room_available(room, check_in, check_out, exclude_booking_id=None):
    """Проверить, свободен ли номер на указанные даты"""
    from .models import Booking  # Локальный импорт, чтобы избежать циклических зависимостей

    bookings = Booking.objects.filter(
        room=room,
        status__in=['pending', 'confirmed'],
        check_in__lt=check_out,
        check_out__gt=check_in
    )

    if exclude_booking_id:
        bookings = bookings.exclude(id=exclude_booking_id)

    return not bookings.exists()