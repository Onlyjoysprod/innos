# bookings/utils.py

from datetime import timedelta
from decimal import Decimal
from .models import Booking


def get_price_for_date(bookable, date):
    """
    Получить цену бронируемой единицы на конкретную дату
    """
    price_obj = bookable.prices.filter(
        start_date__lte=date,
        end_date__gte=date,
        is_active=True
    ).first()
    if price_obj:
        return price_obj.price

    return Decimal('0')


def find_unpriced_dates(bookable, check_in, check_out):
    """
    Возвращает список дат внутри [check_in, check_out), на которые у единицы
    нет активной цены (UnitPrice) — то есть она не продаётся на эти даты.
    Пустой список означает, что весь период покрыт ценами.
    """
    prices = list(bookable.prices.filter(
        is_active=True,
        start_date__lt=check_out,
        end_date__gte=check_in,
    ).values_list('start_date', 'end_date'))

    gaps = []
    current_date = check_in
    while current_date < check_out:
        if not any(start <= current_date <= end for start, end in prices):
            gaps.append(current_date)
        current_date += timedelta(days=1)
    return gaps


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
    Проверить доступность единицы на даты
    """
    bookings = Booking.objects.filter(
        unit=bookable,
        status__in=['pending', 'confirmed'],
        check_in__lt=check_out,
        check_out__gt=check_in
    )

    if exclude_booking:
        bookings = bookings.exclude(id=exclude_booking.id)

    return not bookings.exists()