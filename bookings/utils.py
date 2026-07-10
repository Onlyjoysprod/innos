# bookings/utils.py

from datetime import timedelta
from decimal import Decimal
from .models import Booking

CHANNEL_FIELDS = {
    'front_desk': 'available_front_desk',
    'booking_engine': 'available_booking_engine',
    'ota': 'available_ota',
}


def get_price_for_unit_date(rate_plan, unit, date):
    """Цена тарифа для единицы на конкретную дату (None — не продаётся)."""
    return rate_plan.get_price_for_unit_date(unit, date)


def find_unpriced_dates(rate_plan, unit, check_in, check_out):
    """
    Возвращает список дат внутри [check_in, check_out), на которые у тарифа
    нет цены для этой единицы (закрыто на продажу или период не задан вовсе).
    Пустой список означает, что весь период покрыт ценами.
    """
    gaps = []
    current_date = check_in
    while current_date < check_out:
        if rate_plan.get_price_for_unit_date(unit, current_date) is None:
            gaps.append(current_date)
        current_date += timedelta(days=1)
    return gaps


def calculate_price_for_period(rate_plan, unit, check_in, check_out):
    """Рассчитать итоговую стоимость за период по тарифу."""
    total = Decimal('0')
    current_date = check_in
    while current_date < check_out:
        price = rate_plan.get_price_for_unit_date(unit, current_date)
        total += price or Decimal('0')
        current_date += timedelta(days=1)
    return total


def is_checkin_allowed(rate_plan, unit, check_in_date):
    """
    False, если на дату заезда действует "закрыть на заезд" — уже идущее
    проживание, начатое раньше этой даты, при этом не затрагивается (это
    проверка только про допустимость НОВОГО заезда именно в этот день).
    """
    from rateplans.models import RatePlanPeriod
    return not RatePlanPeriod.objects.filter(
        rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
        start_date__lte=check_in_date, end_date__gte=check_in_date,
        is_active=True, checkin_closed=True,
    ).exists()


def get_eligible_rate_plans(unit, check_in, check_out, channel):
    """
    Тарифы, подключённые к единице, доступные для указанного канала
    ('front_desk' | 'booking_engine' | 'ota'), без пробелов в цене на весь
    период, с разрешённым заездом и подходящим мин. количеством ночей.
    """
    from rateplans.models import RatePlan
    channel_field = CHANNEL_FIELDS[channel]

    candidates = RatePlan.objects.filter(
        **{channel_field: True}, is_active=True, rate_plan_units__unit=unit
    ).distinct()

    nights = (check_out - check_in).days
    eligible = []
    for rate_plan in candidates:
        if nights < rate_plan.get_effective_min_nights():
            continue
        if not is_checkin_allowed(rate_plan, unit, check_in):
            continue
        if not rate_plan.is_within_release_window(check_in):
            continue
        if find_unpriced_dates(rate_plan, unit, check_in, check_out):
            continue
        eligible.append(rate_plan)
    return eligible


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
