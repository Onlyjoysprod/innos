# bookings/utils.py

from datetime import timedelta
from decimal import Decimal
from .models import Booking


def get_price_for_date(bookable, date):
    """
    Получить цену для объекта (номер или апартаменты) на конкретную дату
    """
    # Проверяем гибкие цены
    if hasattr(bookable, 'prices'):
        price_obj = bookable.prices.filter(
            start_date__lte=date,
            end_date__gte=date,
            is_active=True
        ).first()
        if price_obj:
            return price_obj.price

    # Если нет спец. цены, используем базовую (если есть)
    if hasattr(bookable, 'base_price'):
        return bookable.base_price

    return Decimal('0')


def calculate_price_for_period(bookable, check_in, check_out):
    """
    Рассчитать итоговую стоимость за период
    """
    total = Decimal('0')
    current_date = check_in
    while current_date < check_out:
        total += get_price_for_date(bookable, current_date)
        current_date += timedelta(days=1)
    return total


def is_available_for_dates(bookable, check_in, check_out, exclude_booking=None):
    """
    Проверить доступность объекта на даты
    """
    # Определяем тип объекта и фильтр
    if hasattr(bookable, 'hotel'):  # Номер
        bookings = Booking.objects.filter(
            room=bookable,
            status__in=['pending', 'confirmed'],
            check_in__lt=check_out,
            check_out__gt=check_in
        )
    else:  # Апартаменты
        bookings = Booking.objects.filter(
            apartment=bookable,
            status__in=['pending', 'confirmed'],
            check_in__lt=check_out,
            check_out__gt=check_in
        )

    if exclude_booking:
        bookings = bookings.exclude(id=exclude_booking.id)

    return not bookings.exists()