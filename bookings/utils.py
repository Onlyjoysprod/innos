# bookings/utils.py

from datetime import datetime, time, timedelta
from decimal import Decimal
from django.utils import timezone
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


def calculate_cancellation_penalty(booking, at=None):
    """
    Штраф за отмену брони по правилам аннуляции её тарифа (RatePlan), на
    момент `at` (по умолчанию — сейчас). Без rate_plan штраф не считается
    (0) — правило аннуляции есть только у тарифа.
    """
    if not booking.rate_plan_id:
        return Decimal('0')

    rate_plan = booking.rate_plan
    now = at or timezone.now()
    check_in_dt = timezone.make_aware(datetime.combine(booking.check_in, time.min))
    free_days = rate_plan.get_free_cancellation_days_before(booking.check_in)

    if free_days:
        free_threshold = check_in_dt - timedelta(days=free_days)
        if now <= free_threshold:
            return Decimal('0')

    penalty_type = rate_plan.cancellation_penalty_type
    total = booking.total_price

    if penalty_type == 'percent':
        from rateplans.models import round_price
        return round_price(total * (rate_plan.cancellation_penalty_percent / 100), rate_plan.price_rounding)
    if penalty_type == 'fixed':
        return min(rate_plan.cancellation_penalty_amount, total)
    if penalty_type == 'first_night':
        return rate_plan.get_price_for_unit_date(booking.unit, booking.check_in) or Decimal('0')
    if penalty_type == 'full':
        return total
    return Decimal('0')


def get_cheapest_eligible_rate_plan(unit, check_in, check_out, channel):
    """Самый дешёвый подходящий тариф для канала, либо None — нет ни одного."""
    eligible = get_eligible_rate_plans(unit, check_in, check_out, channel)
    if not eligible:
        return None
    return min(eligible, key=lambda rp: calculate_price_for_period(rp, unit, check_in, check_out))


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
