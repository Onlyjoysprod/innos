# bookings/utils.py

from datetime import datetime, time, timedelta
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from .models import Booking, BookingGuest, Guest

CHANNEL_FIELDS = {
    'front_desk': 'available_front_desk',
    'booking_engine': 'available_booking_engine',
    'ota': 'available_ota',
}


def get_price_for_unit_date(rate_plan, unit, date):
    """Цена тарифа для единицы на конкретную дату (None — не продаётся)."""
    return rate_plan.get_price_for_unit_date(unit, date)


def is_sales_closed(rate_plan, unit, date):
    """True, если на эту дату действует RatePlanRestriction.sales_closed=True."""
    from rateplans.models import RatePlanRestriction
    return RatePlanRestriction.objects.filter(
        rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
        start_date__lte=date, end_date__gte=date, is_active=True, sales_closed=True,
    ).exists()


def find_unavailable_dates(rate_plan, unit, check_in, check_out):
    """
    Возвращает список дат внутри [check_in, check_out), на которые бронь по
    тарифу невозможна — либо нет цены на эту дату, либо период явно закрыт
    для бронирования (RatePlanRestriction.sales_closed=True). Цена и запрет
    на бронь — независимые диапазоны, поэтому проверяются отдельно.
    Пустой список означает, что весь период доступен для брони.
    """
    gaps = []
    current_date = check_in
    while current_date < check_out:
        if rate_plan.get_price_for_unit_date(unit, current_date) is None:
            gaps.append(current_date)
        elif is_sales_closed(rate_plan, unit, current_date):
            gaps.append(current_date)
        current_date += timedelta(days=1)
    return gaps


def calculate_price_for_period(rate_plan, unit, check_in, check_out, adults_count=1, child_ages=None):
    """
    Итоговая стоимость проживания за период. Модель цены определяется
    rate_plan.pricing_mode:
    - per_unit — RatePlanPeriod.price это цена за сутки на весь номер, состав
      гостей не влияет на стоимость (use_child_pricing в этом режиме запрещён
      на уровне RatePlan.clean(), поэтому детская надбавка ниже не начисляется);
    - per_guest — цена периода трактуется как цена за сутки на ОДНОГО взрослого,
      умножается на adults_count, плюс надбавка за каждого ребёнка (calculate_children_surcharge).
    """
    total = Decimal('0')
    current_date = check_in
    while current_date < check_out:
        price = rate_plan.get_price_for_unit_date(unit, current_date) or Decimal('0')
        total += price * adults_count if rate_plan.pricing_mode == 'per_guest' else price
        current_date += timedelta(days=1)
    if rate_plan.pricing_mode == 'per_guest':
        total += calculate_children_surcharge(rate_plan, unit, check_in, check_out, child_ages or [])
    return total


def calculate_price_with_adjustment(
    rate_plan, unit, check_in, check_out, adults_count=1, child_ages=None,
    price_adjustment_type=None, price_adjustment_value=None,
):
    """
    calculate_price_for_period() с опциональной наценкой/скидкой поверх
    (percent/fixed, положительное значение — скидка, отрицательное —
    наценка — та же конвенция, что у RatePlan.price_adjustment_percent).
    Наличие price_adjustment_value — само по себе достаточное условие для
    применения (это инструмент только для ручного создания брони, где
    отдельно от него ничего не проверяет is_manual — вызывающий код сам
    решает, передавать ли эти параметры).

    Единственный источник истины для формулы, которую использует и
    BookingSerializer.create() при реальном создании ручной брони, и
    RatePlanViewSet.price_preview() для предпросмотра ДО создания — чтобы
    предпросмотр не мог разойтись с тем, что реально сохранится.
    """
    base_price = calculate_price_for_period(
        rate_plan, unit, check_in, check_out, adults_count=adults_count or 1, child_ages=child_ages,
    )
    if price_adjustment_value:
        from rateplans.models import round_price
        if price_adjustment_type == 'fixed':
            adjusted = base_price - price_adjustment_value
        else:
            adjusted = base_price * (1 - price_adjustment_value / 100)
        base_price = round_price(adjusted, rate_plan.price_rounding)
    return base_price


def get_effective_child_settings(unit):
    """
    (price_age_from, price_age_to) — ближайший явно настроенный уровень по
    цепочке Unit → UnitCategory → Hotel → User(owner) (уровень считается
    настроенным, если на нём child_price_age_from is not None); либо
    (None, None), если не настроено нигде (дети тарифицируются как взрослые).

    Единый диапазон "детской цены": возраст младше age_from — бесплатно,
    age_from..age_to (включительно) — по детской цене, старше age_to — как
    взрослый. Чтобы отключить бесплатное размещение, но оставить детскую
    цену — укажите age_from=0.
    """
    owner = unit.hotel.user if unit.hotel_id else unit.owner
    levels = [unit]
    if unit.category_id:
        levels.append(unit.category)
    if unit.hotel_id:
        levels.append(unit.hotel)
    levels.append(owner)
    for obj in levels:
        if obj is not None and obj.child_price_age_from is not None:
            return obj.child_price_age_from, obj.child_price_age_to
    return None, None


def get_max_child_age(unit):
    """
    Верхняя граница возраста ребёнка для селектора на фронте и валидации
    child_age. Если возрастной диапазон нигде не настроен (Unit/
    UnitCategory/Hotel/User) — дефолт из core.constants.DEFAULT_MAX_CHILD_AGE
    (не 0): отсутствие настроек цены не должно мешать зарегистрировать
    ребёнка в брони вовсе.
    """
    from core.constants import DEFAULT_MAX_CHILD_AGE
    _, age_to = get_effective_child_settings(unit)
    return age_to if age_to is not None else DEFAULT_MAX_CHILD_AGE


def validate_occupancy(unit, adults_count, children_count):
    """
    Вместимость юнита разбита на adult_capacity (универсальные места — туда
    можно поселить и взрослого, и ребёнка) и child_capacity (только для
    детей — взрослый гость такое место занять не может). Поэтому:
    - взрослых должно хватить в пределах adult_capacity (ребёнок может
      занять взрослое место, но не наоборот);
    - сумма гостей — в пределах общей вместимости (adult_capacity + child_capacity).
    """
    if adults_count > unit.adult_capacity:
        raise ValidationError(
            _('"%(unit)s": взрослых мест %(capacity)s, запрошено взрослых гостей %(adults)s') % {
                'unit': unit.name, 'capacity': unit.adult_capacity, 'adults': adults_count,
            }
        )
    total_capacity = unit.total_capacity
    total_guests = adults_count + children_count
    if total_guests > total_capacity:
        raise ValidationError(
            _('"%(unit)s": вместимость %(capacity)s (в т.ч. %(child)s детских мест), '
              'запрошено гостей %(guests)s') % {
                'unit': unit.name, 'capacity': total_capacity,
                'child': unit.child_capacity, 'guests': total_guests,
            }
        )


def get_child_nightly_price(rate_plan, unit, night_date, age):
    """
    Цена за ночь для гостя-ребёнка заданного возраста: бесплатно (age <
    child_price_age_from), по детской цене периода (age_from <= age <=
    age_to и у периода задан child_price), иначе — как у взрослого (нигде не
    настроено, возраст старше age_to, либо диапазон задан, но child_price на
    конкретный период не проставлен).

    Если у тарифа use_child_pricing=False — ребёнок тарифицируется как
    обычный взрослый гость, полной ценой, вне зависимости от возрастных
    настроек Unit/Category/Hotel/Owner: use_child_pricing управляет только
    тем, применяется ли отдельная детская цена, а не тем, можно ли вообще
    зарегистрировать ребёнка в брони (это разрешено всегда).
    """
    if not rate_plan.use_child_pricing:
        return rate_plan.get_price_for_unit_date(unit, night_date) or Decimal('0')
    age_from, age_to = get_effective_child_settings(unit)
    if age_from is not None:
        if age < age_from:
            return Decimal('0')
        if age <= age_to:
            from rateplans.models import RatePlanPeriod
            period = RatePlanPeriod.objects.filter(
                rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
                start_date__lte=night_date, end_date__gte=night_date, is_active=True,
            ).first()
            if period and period.child_price is not None:
                return period.child_price
    return rate_plan.get_price_for_unit_date(unit, night_date) or Decimal('0')


def get_guest_nightly_price(rate_plan, unit, night_date, child_age=None):
    """
    Цена размещения ОДНОГО гостя за одну ночь: child_age=None — взрослый
    (полная цена тарифа за эту ночь), иначе — по возрастным правилам
    (get_child_nightly_price).
    """
    if child_age is not None:
        return get_child_nightly_price(rate_plan, unit, night_date, child_age)
    return rate_plan.get_price_for_unit_date(unit, night_date) or Decimal('0')


def calculate_guest_stay_price(rate_plan, unit, check_in, check_out, child_age=None):
    """
    Стоимость размещения ОДНОГО гостя (взрослого или ребёнка) за весь период —
    используется для симметричного начисления/списания при add_guest/remove_guest
    в pricing_mode='per_guest' (в 'per_unit' состав гостей не влияет на цену
    номера — вызывающие функции гейтят это по pricing_mode).
    """
    total = Decimal('0')
    current_date = check_in
    while current_date < check_out:
        total += get_guest_nightly_price(rate_plan, unit, current_date, child_age)
        current_date += timedelta(days=1)
    return total


def calculate_children_surcharge(rate_plan, unit, check_in, check_out, child_ages):
    """
    Сумма надбавок/цены за гостей-детей за весь период по списку возрастов —
    используется при первоначальном расчёте total_price (см.
    calculate_price_for_period). Решение "бесплатно/по детской цене/как у
    взрослого" на каждого ребёнка принимает get_child_nightly_price — то же
    самое место, что и при add_guest/remove_guest (calculate_guest_stay_price),
    поэтому ребёнок оценивается одинаково независимо от того, добавлен он
    при создании брони или позже.
    """
    if not child_ages or not rate_plan:
        return Decimal('0')
    return sum(
        (calculate_guest_stay_price(rate_plan, unit, check_in, check_out, age) for age in child_ages),
        Decimal('0'),
    )


def get_booking_guest_composition(booking):
    """(adults_count, child_ages) фактического состава гостей уже созданной брони."""
    guests = list(booking.booking_guests.all())
    child_ages = [bg.child_age for bg in guests if bg.child_age is not None]
    return len(guests) - len(child_ages), child_ages


def compute_recalculated_total_price(booking, rate_plan, unit, check_in, check_out):
    """
    Точная формула пересчёта total_price при смене rate_plan/unit/дат на уже
    существующей брони — единственный источник истины и для реального
    сохранения (BookingSerializer.update()), и для предпросмотра переноса
    в шахматке (BookingViewSet.price_preview), чтобы они не могли разойтись.

    booking не мутируется и не сохраняется — состав гостей берётся из его
    текущих booking_guests (это перенос уже существующей брони, а не расчёт
    для новой), а rate_plan/unit/check_in/check_out — переданные кандидаты,
    необязательно совпадающие с текущими полями booking (например при
    предпросмотре переноса на другой тариф/юнит/даты).

    booking.price_adjustment_type/value сюда намеренно не подмешиваются —
    это инструмент только для создания брони (см. BookingSerializer.create()),
    на любой последующий пересчёт (resize, перенос в шахматке) он не
    переприменяется.
    """
    adults_count, child_ages = get_booking_guest_composition(booking)
    base_price = calculate_price_for_period(
        rate_plan, unit, check_in, check_out,
        adults_count=adults_count or 1, child_ages=child_ages,
    )

    extra_fees = Decimal('0')
    if booking.requested_early_checkin:
        extra_fees += rate_plan.calculate_early_checkin_fee(unit, check_in, hours=booking.early_checkin_hours)
    if booking.requested_late_checkout:
        extra_fees += rate_plan.calculate_late_checkout_fee(unit, check_out, hours=booking.late_checkout_hours)

    from django.db.models import Sum, F
    services_total = booking.booking_services.aggregate(
        s=Sum(F('price_at_booking') * F('quantity'))
    )['s'] or Decimal('0')
    service_fee_paid = booking.payments.filter(
        payment_type='service_fee', status='paid'
    ).aggregate(s=Sum('amount'))['s'] or Decimal('0')

    return max(base_price + extra_fees + services_total, service_fee_paid)


def apply_single_guest_pricing(booking_guest):
    """
    Начисляет стоимость ОДНОГО гостя (взрослого или ребёнка), добавленного к
    уже существующей брони через add_guest — аддитивно поверх total_price (как
    services.utils.attach_additional_services), не трогая цену, уже
    посчитанную при создании брони за исходный состав гостей. В
    pricing_mode='per_unit' состав гостей не влияет на цену номера — функция
    не делает ничего.
    """
    booking = booking_guest.booking
    if not booking.rate_plan or booking.rate_plan.pricing_mode != 'per_guest':
        return
    surcharge = calculate_guest_stay_price(
        booking.rate_plan, booking.unit, booking.check_in, booking.check_out, booking_guest.child_age
    )
    if surcharge:
        booking.total_price += surcharge
        booking.save(update_fields=['total_price'])


def remove_single_guest_pricing(booking_guest):
    """Симметрично вычитает стоимость гостя — вызывается перед удалением BookingGuest."""
    booking = booking_guest.booking
    if not booking.rate_plan or booking.rate_plan.pricing_mode != 'per_guest':
        return
    surcharge = calculate_guest_stay_price(
        booking.rate_plan, booking.unit, booking.check_in, booking.check_out, booking_guest.child_age
    )
    if surcharge:
        booking.total_price = max(booking.total_price - surcharge, Decimal('0'))
        booking.save(update_fields=['total_price'])


def find_matching_guest(owner, first_name, last_name, email='', phone=''):
    """
    Ищет уже существующего гостя ЭТОГО ЖЕ владельца (Guest.created_by=owner,
    никогда не матчит гостей другого владельца) — используется везде, где
    гость может вводиться заново (виджет, ручное добавление гостя, импорт
    брони с канала продаж), чтобы один и тот же реальный человек не плодил
    дубли в справочнике. Возвращает None, если совпадений нет — вызывающий
    код сам решает, какими полями создавать нового Guest (здесь эта функция
    ничего не создаёт).

    Два уровня совпадения:
    1. Имя+Фамилия (без учёта регистра) И (телефон совпадает ИЛИ email
       совпадает, без учёта регистра) — уже сохранённые поля найденного
       гостя (документ, дата рождения и т.п.) не трогаем.
    2. Если по контактам не нашли (или их вообще не передали, например
       добавляется гость-компаньон без своего email/телефона) — тот же
       Имя+Фамилия, но среди гостей, у которых И email, И телефон ПУСТЫЕ
       (ранее добавлен без контактов). Нашли — это тот же человек, теперь
       ставший контактным: дозаполняем ему email/телефон и ОЧИЩАЕМ
       middle_name (могло оказаться, что это просто тёзка, а не тот же
       человек — старое отчество больше не гарантированно верно).
    """
    base_qs = Guest.objects.filter(created_by=owner, first_name__iexact=first_name, last_name__iexact=last_name)

    if phone or email:
        contact_filter = Q()
        if phone:
            contact_filter |= Q(phone=phone)
        if email:
            contact_filter |= Q(email__iexact=email)
        guest = base_qs.filter(contact_filter).first()
        if guest:
            return guest

    guest = base_qs.filter(email='', phone='').first()
    if guest:
        guest.email = email
        guest.phone = phone
        guest.middle_name = ''
        guest.save(update_fields=['email', 'phone', 'middle_name'])
        return guest

    return None


def find_or_create_guest(owner, first_name, last_name, email='', phone=''):
    """
    find_matching_guest() + создание нового Guest (только с этими 4 полями),
    если совпадений нет. Для мест, где кроме имени/фамилии/контактов другие
    поля гостя в принципе не приходят (виджет, импорт с канала продаж) — там
    отбрасывать нечего. Если у вызывающего кода могут быть ДОПОЛНИТЕЛЬНЫЕ
    поля (документ, дата рождения и т.п.), которые нужно сохранить при
    создании НОВОГО гостя, используйте find_matching_guest() напрямую и
    создавайте Guest сами (см. GuestViewSet.perform_create) — иначе эти поля
    молча потеряются.
    """
    guest = find_matching_guest(owner, first_name, last_name, email=email, phone=phone)
    if guest:
        return guest
    return Guest.objects.create(
        created_by=owner, first_name=first_name, last_name=last_name, email=email, phone=phone,
    )


def is_checkin_allowed(rate_plan, unit, check_in_date):
    """
    False, если на дату заезда действует "закрыть на заезд" — уже идущее
    проживание, начатое раньше этой даты, при этом не затрагивается (это
    проверка только про допустимость НОВОГО заезда именно в этот день).
    """
    from rateplans.models import RatePlanRestriction
    return not RatePlanRestriction.objects.filter(
        rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
        start_date__lte=check_in_date, end_date__gte=check_in_date,
        is_active=True, checkin_closed=True,
    ).exists()


def is_early_checkin_allowed(rate_plan, unit, check_in_date, exclude_booking=None):
    """
    Ранний заезд возможен, только если тариф вообще поддерживает эту функцию
    (early_checkin_enabled=True) И период на дату заезда это разрешает
    (early_checkin_allowed=True) И в этот же день не выезжает другой гость —
    иначе номер физически может быть ещё занят до стандартного времени выезда.
    """
    if not rate_plan.early_checkin_enabled:
        return False

    from rateplans.models import RatePlanRestriction
    period_allows = RatePlanRestriction.objects.filter(
        rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
        start_date__lte=check_in_date, end_date__gte=check_in_date,
        is_active=True, early_checkin_allowed=True,
    ).exists()
    if not period_allows:
        return False

    conflicting_departures = Booking.objects.filter(
        unit=unit, status__in=['awaiting_payment', 'pending', 'confirmed'], check_out=check_in_date
    )
    if exclude_booking:
        conflicting_departures = conflicting_departures.exclude(id=exclude_booking.id)
    return not conflicting_departures.exists()


def is_late_checkout_allowed(rate_plan, unit, check_out_date, exclude_booking=None):
    """
    Поздний выезд возможен, только если тариф вообще поддерживает эту
    функцию (late_checkout_enabled=True) И период на последнюю ночь брони
    это разрешает (late_checkout_allowed=True) И в этот же день не заезжает
    другой гость — иначе номер понадобится раньше, чем гость планирует его
    освободить.
    """
    if not rate_plan.late_checkout_enabled:
        return False

    from rateplans.models import RatePlanRestriction
    last_night = check_out_date - timedelta(days=1)
    period_allows = RatePlanRestriction.objects.filter(
        rate_plan_unit__rate_plan=rate_plan, rate_plan_unit__unit=unit,
        start_date__lte=last_night, end_date__gte=last_night,
        is_active=True, late_checkout_allowed=True,
    ).exists()
    if not period_allows:
        return False

    conflicting_arrivals = Booking.objects.filter(
        unit=unit, status__in=['awaiting_payment', 'pending', 'confirmed'], check_in=check_out_date
    )
    if exclude_booking:
        conflicting_arrivals = conflicting_arrivals.exclude(id=exclude_booking.id)
    return not conflicting_arrivals.exists()


def get_early_late_checkin_options(rate_plan, unit, check_in, check_out, exclude_booking=None):
    """
    Предпросмотр доступности раннего заезда/позднего выезда для конкретных
    юнита/тарифа/дат — до создания брони, чтобы фронт мог сразу показать
    кнопку активной или серой, не дожидаясь отказа при самом бронировании.

    estimated_fee заполняется для mode='percent' и mode='fixed' (обе полностью
    определены тарифом, доп. ввод не нужен). Для 'hourly' нужен ввод часов —
    estimated_fee остаётся None, но available говорит, показывать ли поле ввода.
    """
    early_available = is_early_checkin_allowed(rate_plan, unit, check_in, exclude_booking)
    late_available = is_late_checkout_allowed(rate_plan, unit, check_out, exclude_booking)

    early = {'available': early_available, 'mode': rate_plan.early_checkin_mode, 'estimated_fee': None}
    if early_available and rate_plan.early_checkin_mode in ('percent', 'fixed'):
        early['estimated_fee'] = rate_plan.calculate_early_checkin_fee(unit, check_in)

    late = {'available': late_available, 'mode': rate_plan.late_checkout_mode, 'estimated_fee': None}
    if late_available and rate_plan.late_checkout_mode in ('percent', 'fixed'):
        late['estimated_fee'] = rate_plan.calculate_late_checkout_fee(unit, check_out)

    return {'early_checkin': early, 'late_checkout': late}


def get_guarantee_notice(rate_plan, unit, check_in, total_price):
    """
    Гарантия бронирования тарифа (RatePlan.guarantee_type=prepayment) больше
    НЕ оплачивается через провайдера при бронировании через виджет — гость
    там сразу платит только сервисный сбор платформы. Вместо оплаты это
    теперь просто уведомление: депозит гость вносит ЛИЧНО владельцу, когда
    тот свяжется с ним для подтверждения (тем же способом, что и остаток
    стоимости проживания — вне сервиса, см. payments.services.
    record_manual_booking_payment для владельческой фиксации такой оплаты).

    Возвращает None, если у тарифа нет гарантии (или брони без rate_plan —
    ручная бронь без тарифа), иначе {"required": True, "amount": "..."}.
    """
    if not rate_plan or rate_plan.guarantee_type != 'prepayment':
        return None
    amount = rate_plan.calculate_guarantee_amount(unit, check_in, total_price)
    return {'required': True, 'amount': str(amount)}


def get_booking_guarantee_notice(booking):
    """
    Версия get_guarantee_notice() для уже СУЩЕСТВУЮЩЕЙ брони (Booking) — в
    отличие от неё, читает не текущие настройки rate_plan, а снимок
    guarantee_required/guarantee_amount, зафиксированный на самой броне в
    момент создания (Booking.save()). Так поле остаётся стабильным, даже
    если тариф впоследствии переключат на другой guarantee_type — прошлые
    брони не должны задним числом "обрастать" или терять депозит, которого
    на момент их создания не было (или наоборот).

    Возвращает None, если гарантия на момент создания не требовалась,
    иначе {"required": True, "amount": "..."}.
    """
    if not booking.guarantee_required:
        return None
    return {'required': True, 'amount': str(booking.guarantee_amount)}


def get_eligible_rate_plans(unit, check_in, check_out, channel, guests_count=None):
    """
    Тарифы, подключённые к единице, доступные для указанного канала
    ('front_desk' | 'booking_engine' | 'ota'), без пробелов в цене на весь
    период, с разрешённым заездом и подходящим мин. количеством ночей.
    guests_count (если известен) дополнительно отсекает тарифы с
    min_guests/max_guests, не покрывающими это количество гостей.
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
        if guests_count is not None and not rate_plan.accepts_guests_count(guests_count):
            continue
        if not is_checkin_allowed(rate_plan, unit, check_in):
            continue
        if not rate_plan.is_within_release_window(check_in):
            continue
        if find_unavailable_dates(rate_plan, unit, check_in, check_out):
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
        if rate_plan.pricing_mode == 'per_guest':
            adults_count, child_ages = get_booking_guest_composition(booking)
            adult_price = rate_plan.get_price_for_unit_date(booking.unit, booking.check_in) or Decimal('0')
            children_total = sum(
                (get_child_nightly_price(rate_plan, booking.unit, booking.check_in, age) for age in child_ages),
                Decimal('0'),
            )
            return adult_price * (adults_count or 1) + children_total
        return rate_plan.get_price_for_unit_date(booking.unit, booking.check_in) or Decimal('0')
    if penalty_type == 'full':
        return total
    return Decimal('0')


def get_cheapest_eligible_rate_plan(unit, check_in, check_out, channel, adults_count=1, child_ages=None):
    """
    Самый дешёвый подходящий тариф для канала, либо None — нет ни одного.
    adults_count/child_ages — фактический состав гостей (если уже известен на
    момент выбора тарифа, например при создании брони через виджет): влияет
    на сравнение стоимости для тарифов с pricing_mode='per_guest', а также
    отсекает тарифы, у которых общее количество гостей не подходит под их
    min_guests/max_guests (RatePlan.accepts_guests_count).
    """
    child_ages = child_ages or []
    eligible = get_eligible_rate_plans(
        unit, check_in, check_out, channel, guests_count=adults_count + len(child_ages)
    )
    if not eligible:
        return None
    return min(
        eligible,
        key=lambda rp: calculate_price_for_period(rp, unit, check_in, check_out, adults_count, child_ages),
    )


def is_available_for_dates(bookable, check_in, check_out, exclude_booking=None):
    """
    Проверить доступность единицы на даты. Помимо обычного пересечения ночей
    учитывает уже одобренные (см. requested_late_checkout/requested_early_checkin
    на bookings.models.Booking — это не "запрошено, ждёт решения", а
    результат синхронной проверки is_late_checkout_allowed/is_early_checkin_allowed
    при создании соседней брони, т.е. фактически уже предоставлено) выходы за
    стандартные час заезда/выезда соседних броней на граничный день:
    - если соседняя бронь выехала в день check_in этой брони, но с
      requested_late_checkout=True — номер физически ещё занят, день блокируется;
    - если соседняя бронь заезжает в день check_out этой брони, но с
      requested_early_checkin=True — зеркально то же самое.
    """
    bookings = Booking.objects.filter(
        unit=bookable,
        status__in=['awaiting_payment', 'pending', 'confirmed'],
    ).filter(
        Q(check_in__lt=check_out, check_out__gt=check_in) |
        Q(check_out=check_in, requested_late_checkout=True) |
        Q(check_in=check_out, requested_early_checkin=True)
    )

    if exclude_booking:
        bookings = bookings.exclude(id=exclude_booking.id)

    return not bookings.exists()


def get_units_without_full_price_coverage(units, start_date, end_date):
    """
    Из units — те, у которых НИ ОДИН активный тариф с available_front_desk=True
    не покрывает без пробелов диапазон [start_date, end_date] (обе даты
    включительно). Для дашборда — предупредить владельца, что скоро не будет
    цены на какие-то даты, до того, как гость упрётся в отказ при брони.

    Один bulk-запрос на каждую из RatePlanUnit/RatePlanPeriod вместо проверки
    день-в-день на каждый юнит по отдельности (в отличие от find_unavailable_dates,
    рассчитанной на один юнит/один тариф за раз — для дашборда по многим
    юнитам это было бы N+1). Учитывает только price_mode='manual' тарифы —
    у 'derived' тарифов нет собственных RatePlanPeriod, их покрытие зависит
    от тарифа-источника и в этот bulk-запрос не разворачивается (сознательное
    упрощение: юнит, продающийся только по derived-тарифу, может попасть в
    список предупреждений, даже если фактически покрыт через источник).
    """
    from rateplans.models import RatePlanUnit, RatePlanPeriod

    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        return units.none()

    rpus = list(RatePlanUnit.objects.filter(
        unit_id__in=unit_ids, rate_plan__is_active=True,
        rate_plan__available_front_desk=True, rate_plan__price_mode='manual',
    ).values('id', 'unit_id'))
    rpu_to_unit = {r['id']: r['unit_id'] for r in rpus}

    periods = RatePlanPeriod.objects.filter(
        rate_plan_unit_id__in=list(rpu_to_unit.keys()),
        start_date__lte=end_date, end_date__gte=start_date, is_active=True,
    ).values('rate_plan_unit_id', 'start_date', 'end_date')

    intervals_by_rpu = {}
    for p in periods:
        intervals_by_rpu.setdefault(p['rate_plan_unit_id'], []).append((p['start_date'], p['end_date']))

    def is_fully_covered(intervals):
        cursor = start_date
        for interval_start, interval_end in sorted(intervals):
            if interval_start > cursor:
                return False
            cursor = max(cursor, interval_end + timedelta(days=1))
            if cursor > end_date:
                return True
        return cursor > end_date

    covered_unit_ids = set()
    for rpu_id, intervals in intervals_by_rpu.items():
        unit_id = rpu_to_unit[rpu_id]
        if unit_id not in covered_unit_ids and is_fully_covered(intervals):
            covered_unit_ids.add(unit_id)

    uncovered_ids = [uid for uid in unit_ids if uid not in covered_unit_ids]
    return units.filter(id__in=uncovered_ids)


def get_occupancy_by_unit(unit_ids, start_date, end_date):
    """
    Занятость по дням сразу для набора юнитов за диапазон [start_date, end_date]
    (обе даты включительно) — один запрос на брони + один на основных
    гостей вместо запроса на каждый юнит/день по отдельности. Используется и
    в "шахматке" (RatePlan.get_calendar_bulk), и в /api/v1/bookings/occupancy/.

    Возвращает {unit_id: {date_iso: booking_info}} — только даты, где юнит
    занят; отсутствие даты в словаре юнита означает "свободно". booking_info:
    {"booking_id", "guest_name", "check_in", "check_out", "status",
    "total_price", "paid_amount", "service_fee_paid_amount", "amount_due",
    "currency", "guests_need_reconciliation", "requested_early_checkin",
    "requested_late_checkout"}.

    Занятые даты — это не только "ночи" [check_in, check_out), но и день
    check_out, если у брони одобрен requested_late_checkout (requested_early_checkin/
    requested_late_checkout — это не "запрошено, ждёт решения", а синхронно
    провалидированный и предоставленный при создании брони факт, см.
    is_early_checkin_allowed/is_late_checkout_allowed и is_available_for_dates).
    День check_out НЕ входит в обычный цикл по ночам (последняя ночь —
    check_out - 1), поэтому его нужно добавлять отдельно. requested_early_checkin
    отдельного дня не добавляет — конфликт, который он создаёт (см.
    is_available_for_dates), приходится на сам check_in брони, а этот день и
    так уже покрыт обычным циклом по ночам независимо от флага; день ПЕРЕД
    check_in при этом не блокируется никакой реальной проверкой — ранний заезд
    "съедает" буфер того же дня check_in, а не предыдущие сутки.
    guest_name берётся так же, как BookingSerializer.get_main_guest()
    (основной гость через booking_guests.filter(is_main=True)); paid_amount —
    только manual (оплачено напрямую владельцу минус возвращённое, как
    Booking.get_paid_amount()/get_manual_paid_amount()); service_fee_paid_amount —
    отдельно, оплаченный сервисный сбор (Booking.get_service_fee_paid_amount());
    amount_due — total_price минус ОБЕ части вместе, не меньше 0 (как
    Booking.get_amount_due()). Всё одним batch-запросом на весь диапазон
    сразу, а не по вызову метода на каждую бронь отдельно — чтобы в
    "шахматке" можно было и красить ячейку по факту оплаты, и компактно
    показать "оплачено/итого" прямо в прямоугольнике брони, без N+1 по
    бронированиям.

    guests_need_reconciliation — та же логика, что и
    BookingSerializer.get_guest_registration_status() (см. её
    ready_for_registration), сведённая к одному булеву флагу: True, если
    число заведённых booking_guests не совпадает с заявленным guests_count
    ЛИБО среди заведённых именных гостей (guest_id задан) у кого-то не
    заполнены все поля из Guest.REGISTRATION_REQUIRED_FIELDS (данные для
    передачи в МВД — единая форма для всех гостей, не только иностранных).
    Тоже двумя batch-запросами на весь диапазон, без N+1 по бронированиям.
    """
    from django.db.models import Count, Q, Sum, F
    from payments.models import Payment

    unit_ids = list(unit_ids)
    if not unit_ids:
        return {}

    bookings = list(Booking.objects.filter(
        unit_id__in=unit_ids, status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
        # check_out__gte (вместо __gt) — чтобы не потерять брони, которые
        # задевают диапазон только через requested_late_checkout (см. разметку
        # check_out ниже), а не обычными ночами.
        check_in__lte=end_date, check_out__gte=start_date,
    ))
    if not bookings:
        return {}

    booking_ids = [b.id for b in bookings]

    # currency — привязана к владельцу (accounts.User.currency), не к самому
    # юниту (Unit.user — property, hotel.user либо owner, не поле БД, ORM
    # join'ом не достать) — один batch-запрос на все юниты диапазона, чтобы
    # не дёргать booking.unit.user на каждой брони по отдельности (N+1).
    from units.models import Unit
    currency_by_unit = {
        unit.id: unit.user.currency
        for unit in Unit.objects.filter(id__in=unit_ids).select_related('hotel__user', 'owner')
    }

    guest_name_by_booking = {}
    for bg in BookingGuest.objects.filter(
        booking_id__in=booking_ids, is_main=True
    ).select_related('guest'):
        guest_name_by_booking[bg.booking_id] = bg.guest.get_full_name() if bg.guest_id else None

    # paid_amount (только manual, за вычетом уже возвращённого) и
    # service_fee_paid_amount — раздельно, та же логика, что и в
    # Booking.get_paid_amount()/get_service_fee_paid_amount(), продублирована
    # здесь одним batch-запросом на весь диапазон вместо N+1 по бронированиям.
    manual_paid_by_booking = {
        row['booking_id']: row['total'] for row in
        Payment.objects.filter(
            booking_id__in=booking_ids, status='paid', payment_type='manual',
        ).values('booking_id').annotate(total=Sum(F('amount') - F('refunded_amount')))
    }
    service_fee_paid_by_booking = {
        row['booking_id']: row['total'] for row in
        Payment.objects.filter(
            booking_id__in=booking_ids, status='paid', payment_type='service_fee',
        ).values('booking_id').annotate(total=Sum('amount'))
    }

    # registered_guests_count — ВСЕ booking_guests (включая детей без
    # своего профиля, guest_id=None), как обычный len(booking_guests) в
    # get_guest_registration_status().
    registered_count_by_booking = {
        row['booking_id']: row['count'] for row in
        BookingGuest.objects.filter(booking_id__in=booking_ids).values('booking_id').annotate(count=Count('id'))
    }
    # guests_without_documents — среди ИМЕННЫХ гостей (guest_id задан),
    # кому не хватает данных для передачи в МВД — те же поля, что и в
    # Guest.REGISTRATION_REQUIRED_FIELDS/is_registration_data_complete()
    # (единая форма для всех гостей, не только иностранных). DateField не
    # бывает пустой строкой в БД — для них проверяем только isnull, иначе
    # СУБД упадёт на сравнении даты с ''.
    date_fields = {'date_of_birth', 'document_issue_date'}
    missing_data_q = Q()
    for field in Guest.REGISTRATION_REQUIRED_FIELDS:
        missing_data_q |= Q(**{f'guest__{field}__isnull': True})
        if field not in date_fields:
            missing_data_q |= Q(**{f'guest__{field}': ''})

    missing_docs_by_booking = {
        row['booking_id']: row['count'] for row in
        BookingGuest.objects.filter(
            booking_id__in=booking_ids, guest_id__isnull=False
        ).filter(missing_data_q).values('booking_id').annotate(count=Count('id'))
    }

    result = {}
    for booking in bookings:
        paid_amount = manual_paid_by_booking.get(booking.id) or Decimal('0')
        service_fee_paid_amount = service_fee_paid_by_booking.get(booking.id) or Decimal('0')
        registered_count = registered_count_by_booking.get(booking.id, 0)
        guests_need_reconciliation = (
            (registered_count != booking.guests_count if booking.guests_count else False)
            or missing_docs_by_booking.get(booking.id, 0) > 0
        )
        info = {
            'booking_id': booking.id,
            'guest_name': guest_name_by_booking.get(booking.id),
            'check_in': booking.check_in.isoformat(),
            'check_out': booking.check_out.isoformat(),
            'status': booking.status,
            'total_price': booking.total_price,
            'paid_amount': paid_amount,
            'service_fee_paid_amount': service_fee_paid_amount,
            'amount_due': max(booking.total_price - paid_amount - service_fee_paid_amount, Decimal('0')),
            'currency': currency_by_unit.get(booking.unit_id),
            'guests_need_reconciliation': guests_need_reconciliation,
            'requested_early_checkin': booking.requested_early_checkin,
            'requested_late_checkout': booking.requested_late_checkout,
        }
        current = max(booking.check_in, start_date)
        last_day = min(booking.check_out - timedelta(days=1), end_date)
        while current <= last_day:
            result.setdefault(booking.unit_id, {})[current.isoformat()] = info
            current += timedelta(days=1)

        # check_out — граничный день, занятый не "ночью", а одобренным поздним
        # выездом (см. is_available_for_dates) — не входит в цикл по ночам
        # выше (последняя ночь check_out - 1), поэтому добавляется отдельно.
        # requested_early_checkin отдельного дня не добавляет — конфликт,
        # который он создаёт, приходится на сам check_in брони, а тот уже
        # покрыт циклом по ночам выше независимо от флага (см. докстринг).
        if booking.requested_late_checkout and start_date <= booking.check_out <= end_date:
            result.setdefault(booking.unit_id, {})[booking.check_out.isoformat()] = info
    return result


def get_occupied_dates_by_unit(unit_ids, start_date, end_date):
    """
    Облегчённая версия get_occupancy_by_unit только с занятыми датами, без
    сопутствующей информации о брони (гость/оплата/т.п.) — для публичного
    виджета (WidgetAvailabilityView), которому в принципе нельзя отдавать
    детали чужих броней, только "занято/свободно". Та же семантика
    занятости, что и is_available_for_dates/get_occupancy_by_unit: обычные
    ночи [check_in, check_out) плюс граничный check_out день при одобренном
    requested_late_checkout; requested_early_checkin отдельного дня не
    добавляет — конфликт приходится на сам check_in, уже покрытый обычным
    циклом по ночам (см. докстринг get_occupancy_by_unit).

    Возвращает {unit_id: {date, ...}} — set() дат внутри [start_date, end_date].
    """
    if not unit_ids:
        return {}

    bookings = Booking.objects.filter(
        unit_id__in=unit_ids, status__in=['awaiting_payment', 'pending', 'confirmed'],
        check_in__lte=end_date, check_out__gte=start_date,
    ).values('unit_id', 'check_in', 'check_out', 'requested_late_checkout')

    occupied = {}
    for b in bookings:
        days = occupied.setdefault(b['unit_id'], set())
        current = max(b['check_in'], start_date)
        last_night = min(b['check_out'] - timedelta(days=1), end_date)
        while current <= last_night:
            days.add(current)
            current += timedelta(days=1)
        if b['requested_late_checkout'] and start_date <= b['check_out'] <= end_date:
            days.add(b['check_out'])
    return occupied


def get_sellable_dates_by_unit(units, start_date, end_date, channel='booking_engine'):
    """
    Bulk-версия find_unavailable_dates "наоборот" — для каждого юнита из
    `units` набор дат внутри [start_date, end_date], на которые у него есть
    цена (RatePlanPeriod) хотя бы по одному активному тарифу, годному для
    `channel`, и эта дата не закрыта продажами (RatePlanRestriction.sales_closed).
    Дата может быть покрыта одним тарифом юнита и одновременно закрыта
    другим — юнит всё равно продаётся (используется хотя бы один открытый
    вариант), поэтому объединение (price ИЛИ price-minus-closed) считается
    отдельно по каждому rate_plan_unit, а результаты по юниту — объединяются.

    Не учитывает min_nights/release-window/checkin_closed (см.
    is_within_release_window/is_checkin_allowed/RatePlan.get_effective_min_nights) —
    это ограничения на СТЫК/длину конкретного диапазона проживания, а не на
    отдельный день сам по себе, поэтому в календарь "занято/свободно" не
    попадают (проявятся понятной ошибкой уже при попытке создать бронь на
    выбранные даты, как и раньше — см. get_eligible_rate_plans).

    Возвращает {unit_id: {date, ...}}.
    """
    from rateplans.models import RatePlanUnit, RatePlanPeriod, RatePlanRestriction

    channel_field = CHANNEL_FIELDS[channel]
    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        return {}

    rpu_to_unit = dict(RatePlanUnit.objects.filter(
        unit_id__in=unit_ids, rate_plan__is_active=True, **{f'rate_plan__{channel_field}': True},
    ).values_list('id', 'unit_id'))
    if not rpu_to_unit:
        return {}

    def _expand(rows):
        by_rpu = {}
        for row in rows:
            days = by_rpu.setdefault(row['rate_plan_unit_id'], set())
            current = max(row['start_date'], start_date)
            last = min(row['end_date'], end_date)
            while current <= last:
                days.add(current)
                current += timedelta(days=1)
        return by_rpu

    priced_by_rpu = _expand(RatePlanPeriod.objects.filter(
        rate_plan_unit_id__in=rpu_to_unit.keys(), is_active=True,
        start_date__lte=end_date, end_date__gte=start_date,
    ).values('rate_plan_unit_id', 'start_date', 'end_date'))
    closed_by_rpu = _expand(RatePlanRestriction.objects.filter(
        rate_plan_unit_id__in=rpu_to_unit.keys(), is_active=True, sales_closed=True,
        start_date__lte=end_date, end_date__gte=start_date,
    ).values('rate_plan_unit_id', 'start_date', 'end_date'))

    sellable = {}
    for rpu_id, unit_id in rpu_to_unit.items():
        open_days = priced_by_rpu.get(rpu_id, set()) - closed_by_rpu.get(rpu_id, set())
        sellable.setdefault(unit_id, set()).update(open_days)
    return sellable


def get_unavailable_calendar_dates(units, start_date, end_date, channel='booking_engine', require_dates_by_unit=None):
    """
    Для публичного календаря виджета (WidgetAvailabilityView, mode=checkin —
    режим по умолчанию) — даты внутри [start_date, end_date], на которые НИ
    ОДИН юнит из `units` не может принять заезд. Юнит годится для заезда в
    дату D, только если ночь D у него свободна и продаётся (см.
    get_occupied_dates_by_unit/get_sellable_dates_by_unit), И у него есть
    хотя бы одна РЕАЛЬНО ДОСТИЖИМАЯ дата выезда после D — иначе mode=checkin
    показывал бы дату доступной, а следующий запрос mode=checkout для неё
    возвращал бы пустоту (тупик без объяснения для гостя). "Достижимая"
    означает то же самое, что проверяет get_unavailable_checkout_dates:
    непрерывная свободность ночей от D и отсутствие конфликта раннего
    заезда соседней брони (get_early_checkin_conflict_dates_by_unit) на
    саму дату выезда. Пустой `units` (виджет без единиц в области
    действия) — считаем недоступными вообще все даты диапазона,
    бронировать нечего.

    require_dates_by_unit — необязательный доп. фильтр (WidgetAvailabilityView,
    ?early_checkin=true): {unit_id: {date, ...}} дат, на которые ДОПОЛНИТЕЛЬНО
    должно быть открыто нужное (см. get_restriction_flag_dates_by_unit). Не
    заменяет проверку занятости/продажи/достижимости выезда, а сужает её —
    юнит учитывается для даты, только если она входит и в это множество
    тоже. None (по умолчанию) — доп. фильтра нет, поведение как раньше.

    Возвращает отсортированный список date.
    """
    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        unavailable = []
        current = start_date
        while current <= end_date:
            unavailable.append(current)
            current += timedelta(days=1)
        return unavailable

    occupied_by_unit = get_occupied_dates_by_unit(unit_ids, start_date, end_date)
    sellable_by_unit = get_sellable_dates_by_unit(units, start_date, end_date, channel=channel)
    # +1 день сверх диапазона — чтобы конфликт раннего заезда соседа был
    # известен и для даты выезда сразу за последней ночью диапазона (когда
    # непрерывный "прогон" свободности упирается в конец start_date..end_date,
    # а не в реально занятую ночь).
    conflict_by_unit = get_early_checkin_conflict_dates_by_unit(unit_ids, start_date, end_date + timedelta(days=1))

    reachable_by_unit = {}
    for uid in unit_ids:
        occ = occupied_by_unit.get(uid, set())
        sell = sellable_by_unit.get(uid, set())
        conflict = conflict_by_unit.get(uid, set())
        reachable = set()

        # Один проход по диапазону: копим текущий "прогон" непрерывно
        # свободных+продающихся ночей, на его закрытии (первая занятая/
        # непродающаяся ночь, включая сентинел end_date+1) сразу считаем,
        # какие даты заезда внутри этого прогона реально достижимы.
        run_start = None
        night = start_date
        sentinel = end_date + timedelta(days=1)
        while night <= sentinel:
            free_night = night <= end_date and night in sell and night not in occ
            if free_night:
                if run_start is None:
                    run_start = night
            elif run_start is not None:
                run_end = night - timedelta(days=1)
                # Максимальная дата выезда в (run_start, run_end+1], не
                # попадающая в конфликт раннего заезда соседней брони.
                max_good = None
                d = run_start + timedelta(days=1)
                last_checkout = run_end + timedelta(days=1)
                while d <= last_checkout:
                    if d not in conflict:
                        max_good = d
                    d += timedelta(days=1)
                if max_good is not None:
                    d = run_start
                    while d < max_good:
                        reachable.add(d)
                        d += timedelta(days=1)
                run_start = None
            night += timedelta(days=1)
        reachable_by_unit[uid] = reachable

    unavailable = []
    current = start_date
    while current <= end_date:
        any_free = any(
            current in reachable_by_unit.get(uid, ())
            and (require_dates_by_unit is None or current in require_dates_by_unit.get(uid, ()))
            for uid in unit_ids
        )
        if not any_free:
            unavailable.append(current)
        current += timedelta(days=1)
    return unavailable


def get_early_checkin_conflict_dates_by_unit(unit_ids, start_date, end_date):
    """
    {unit_id: {date, ...}} — даты внутри [start_date, end_date], на которые
    у юнита уже заезжает (check_in) ДРУГАЯ бронь с одобренным ранним заездом
    (requested_early_checkin=True). Для режима mode=checkout виджета
    (get_unavailable_checkout_dates) — см. is_available_for_dates:
    Q(check_in=check_out, requested_early_checkin=True) — гость не может
    выехать с этого юнита в день, когда сосед уже фактически заехал раньше.
    """
    if not unit_ids:
        return {}
    rows = Booking.objects.filter(
        unit_id__in=unit_ids, status__in=['awaiting_payment', 'pending', 'confirmed'],
        requested_early_checkin=True, check_in__gte=start_date, check_in__lte=end_date,
    ).values('unit_id', 'check_in')
    result = {}
    for row in rows:
        result.setdefault(row['unit_id'], set()).add(row['check_in'])
    return result


def get_unavailable_checkout_dates(units, check_in, start_date, end_date, channel='booking_engine', require_dates_by_unit=None):
    """
    Для режима mode=checkout WidgetAvailabilityView — даты выезда внутри
    [start_date, end_date] (после check_in), недоступные ни для одного
    юнита из `units` при уже выбранном заезде check_in.

    В отличие от get_unavailable_calendar_dates (режим checkin, где каждый
    день независим), здесь нужна НЕПРЕРЫВНОСТЬ: юнит валиден как источник
    даты выезда D, только если свободны И продаются ВСЕ ночи [check_in, D)
    на этом юните — как только встречается первая занятая/непродающаяся
    ночь начиная с check_in, все более поздние даты выезда для ЭТОГО юнита
    уже недоступны (но дата в целом может остаться доступной через другой
    юнит области виджета).

    Сам день D не обязан быть свободен — обычная пересменка (кто-то другой
    заезжает в тот же день на этот же юнit) не конфликт. Исключение — если у
    той, другой, брони одобрен ранний заезд именно на день D (см.
    get_early_checkin_conflict_dates_by_unit) — тогда номер нужен раньше
    стандартного времени заезда, выехать в этот день с этого юнита нельзя.

    require_dates_by_unit — см. get_unavailable_calendar_dates (тот же
    смысл, используется для ?late_checkout=true — get_restriction_flag_dates_by_unit
    с output_shift_days=1, т.к. late_checkout_allowed проверяется на
    последнюю ночь check_out - 1, см. is_late_checkout_allowed). Здесь НЕ
    воспроизводится вторая половина is_late_checkout_allowed (запрет, если в
    этот день кто угодно ещё заезжает) — это актуально только в момент
    реального бронирования, а не для календарной подсветки.

    Возвращает отсортированный список date.
    """
    unit_ids = list(units.values_list('id', flat=True))
    first_possible = max(start_date, check_in + timedelta(days=1))

    if not unit_ids:
        unavailable = []
        current = first_possible
        while current <= end_date:
            unavailable.append(current)
            current += timedelta(days=1)
        return unavailable

    occupied_by_unit = get_occupied_dates_by_unit(unit_ids, check_in, end_date)
    sellable_by_unit = get_sellable_dates_by_unit(units, check_in, end_date, channel=channel)
    conflict_by_unit = get_early_checkin_conflict_dates_by_unit(unit_ids, check_in, end_date)

    # Первая "плохая" (занятая или непродающаяся) ночь начиная с check_in —
    # всё, что раньше нее, у юнита свободно непрерывно. Сентинел end_date+1,
    # если плохих ночей в диапазоне не нашлось вовсе (юнит свободен до конца
    # запрошенного диапазона).
    blocked_at_by_unit = {}
    for uid in unit_ids:
        occ = occupied_by_unit.get(uid, set())
        sell = sellable_by_unit.get(uid, set())
        blocked_at = end_date + timedelta(days=1)
        night = check_in
        while night <= end_date:
            if night in occ or night not in sell:
                blocked_at = night
                break
            night += timedelta(days=1)
        blocked_at_by_unit[uid] = blocked_at

    unavailable = []
    current = first_possible
    while current <= end_date:
        any_ok = False
        for uid in unit_ids:
            if current > blocked_at_by_unit[uid]:
                continue
            if current in conflict_by_unit.get(uid, ()):
                continue
            if require_dates_by_unit is not None and current not in require_dates_by_unit.get(uid, ()):
                continue
            any_ok = True
            break
        if not any_ok:
            unavailable.append(current)
        current += timedelta(days=1)
    return unavailable


def get_restriction_flag_dates_by_unit(units, start_date, end_date, flag, channel='booking_engine', output_shift_days=0):
    """
    {unit_id: {date, ...}} — даты D внутри [start_date, end_date], для
    которых покрывающая RatePlanRestriction (по активному тарифу юнита,
    годному для `channel`) имеет `flag`=True (early_checkin_allowed или
    late_checkout_allowed). RatePlanRestriction.clean() уже гарантирует, что
    flag=True невозможен без соответствующего RatePlan.<flag минус _allowed
    плюс _enabled>=True — уровень тарифа поэтому отдельно не перепроверяется.

    output_shift_days сдвигает дату в выводе относительно даты, реально
    покрытой restriction-строкой:
    - 0 — для флагов, проверяемых на саму дату (early_checkin_allowed —
      день заезда, см. is_early_checkin_allowed);
    - 1 — для флагов, проверяемых на день РАНЬШЕ даты в выводе
      (late_checkout_allowed — последняя ночь = check_out - 1, см.
      is_late_checkout_allowed) — то есть покрытая restriction'ом дата X
      означает "дата выезда X + 1 подходит для позднего выезда".

    Используется WidgetAvailabilityView как require_dates_by_unit для
    get_unavailable_calendar_dates/get_unavailable_checkout_dates.
    """
    from rateplans.models import RatePlanUnit, RatePlanRestriction

    channel_field = CHANNEL_FIELDS[channel]
    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        return {}

    covered_from = start_date - timedelta(days=output_shift_days)
    covered_to = end_date - timedelta(days=output_shift_days)

    rpu_to_unit = dict(RatePlanUnit.objects.filter(
        unit_id__in=unit_ids, rate_plan__is_active=True, **{f'rate_plan__{channel_field}': True},
    ).values_list('id', 'unit_id'))
    if not rpu_to_unit:
        return {}

    rows = RatePlanRestriction.objects.filter(
        rate_plan_unit_id__in=rpu_to_unit.keys(), is_active=True, **{flag: True},
        start_date__lte=covered_to, end_date__gte=covered_from,
    ).values('rate_plan_unit_id', 'start_date', 'end_date')

    result = {}
    for row in rows:
        unit_id = rpu_to_unit[row['rate_plan_unit_id']]
        days = result.setdefault(unit_id, set())
        current = max(row['start_date'], covered_from)
        last = min(row['end_date'], covered_to)
        while current <= last:
            days.add(current + timedelta(days=output_shift_days))
            current += timedelta(days=1)
    return result


def get_early_checkin_available_dates_by_unit(units, start_date, end_date, channel='booking_engine'):
    """
    {unit_id: {date, ...}} — даты внутри [start_date, end_date], на которые у
    юнита ФАКТИЧЕСКИ доступен ранний заезд — та же проверка, что и
    is_early_checkin_allowed (используется на единичном юните WidgetUnit.
    checkin_options и WidgetUnitFilter.filter_early_checkin), только батчем
    сразу для набора юнитов и диапазона дат:
    - RatePlanRestriction.early_checkin_allowed=True на эту дату
      (get_restriction_flag_dates_by_unit), И
    - в этот день у юнита не выезжает (check_out) НИКАКАЯ другая активная
      бронь — независимо от того, был ли у неё одобрен requested_late_checkout
      (номер физически может быть ещё занят до стандартного времени выезда,
      см. docstring is_early_checkin_allowed).

    Раньше WidgetAvailabilityView (?mode=checkin&early_checkin=true) проверял
    только первое условие — календарь мог подсвечивать зелёным дату, на
    которую GET /units/?early_checkin=true и checkin_options уже корректно
    показывали недоступность (конфликт с выездом соседней брони). Эта
    функция — общая точка правды для обоих эндпоинтов.

    Используется как require_dates_by_unit для get_unavailable_calendar_dates.
    """
    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        return {}

    allowed_by_unit = get_restriction_flag_dates_by_unit(
        units, start_date, end_date, 'early_checkin_allowed', channel=channel, output_shift_days=0,
    )
    if not allowed_by_unit:
        return {}

    departure_rows = Booking.objects.filter(
        unit_id__in=allowed_by_unit.keys(), status__in=['awaiting_payment', 'pending', 'confirmed'],
        check_out__gte=start_date, check_out__lte=end_date,
    ).values('unit_id', 'check_out')
    departures_by_unit = {}
    for row in departure_rows:
        departures_by_unit.setdefault(row['unit_id'], set()).add(row['check_out'])

    result = {}
    for unit_id, allowed_dates in allowed_by_unit.items():
        remaining = allowed_dates - departures_by_unit.get(unit_id, set())
        if remaining:
            result[unit_id] = remaining
    return result


def get_late_checkout_available_dates_by_unit(units, start_date, end_date, channel='booking_engine'):
    """
    {unit_id: {date, ...}} — даты ВЫЕЗДА внутри [start_date, end_date], на
    которые у юнита ФАКТИЧЕСКИ доступен поздний выезд — зеркальная версия
    get_early_checkin_available_dates_by_unit для is_late_checkout_allowed:
    - RatePlanRestriction.late_checkout_allowed=True на последнюю ночь
      (date - 1), см. get_restriction_flag_dates_by_unit(output_shift_days=1), И
    - в саму дату выезда у юнита не заезжает (check_in) НИКАКАЯ другая
      активная бронь — независимо от того, был ли у неё одобрен
      requested_early_checkin (номер понадобится раньше, чем гость
      планирует его освободить, см. docstring is_late_checkout_allowed).

    Второе условие СТРОЖЕ, чем конфликт из get_early_checkin_conflict_dates_by_unit
    (используемый в get_unavailable_checkout_dates независимо от этого
    фильтра) — тот блокирует обычный (не поздний) выезд, только если у
    заезжающей брони одобрен requested_early_checkin; здесь же блокируется
    ЛЮБОЙ заезд в этот день, т.к. поздний выезд по определению покушается на
    время, когда номер уже может понадобиться следующему гостю. Без этой
    функции WidgetAvailabilityView (?mode=checkout&late_checkout=true) считал
    только первое условие и мог показать дату выезда доступной для позднего
    выезда, даже когда в этот день кто-то заезжает — расхождение с реальной
    is_late_checkout_allowed при создании брони.

    Используется как require_dates_by_unit для get_unavailable_checkout_dates.
    """
    unit_ids = list(units.values_list('id', flat=True))
    if not unit_ids:
        return {}

    allowed_by_unit = get_restriction_flag_dates_by_unit(
        units, start_date, end_date, 'late_checkout_allowed', channel=channel, output_shift_days=1,
    )
    if not allowed_by_unit:
        return {}

    arrival_rows = Booking.objects.filter(
        unit_id__in=allowed_by_unit.keys(), status__in=['awaiting_payment', 'pending', 'confirmed'],
        check_in__gte=start_date, check_in__lte=end_date,
    ).values('unit_id', 'check_in')
    arrivals_by_unit = {}
    for row in arrival_rows:
        arrivals_by_unit.setdefault(row['unit_id'], set()).add(row['check_in'])

    result = {}
    for unit_id, allowed_dates in allowed_by_unit.items():
        remaining = allowed_dates - arrivals_by_unit.get(unit_id, set())
        if remaining:
            result[unit_id] = remaining
    return result


def get_pricing_availability_by_unit(unit_ids, start_date, end_date):
    """
    Для каждого юнита и даты — доступен ли он к продаже хоть по одному из
    привязанных тарифов (RatePlanUnit — юнит может быть подключён к
    нескольким сразу): есть проставленная цена И sales_closed=False.
    Возвращает {unit_id: {date_iso: bool}}, плотная сетка на весь диапазон
    [start_date, end_date] (обе даты включительно).

    Батчится не по юниту, а по тарифу — тарифов у аккаунта обычно намного
    меньше, чем юнитов, а RatePlan.get_calendar_bulk() уже сам батчит расчёт
    цены/ограничений по всем переданным юнитам одним проходом. На каждый
    тариф, привязанный хоть к одному из unit_ids, — один вызов
    get_calendar_bulk (для его собственных привязанных юнитов), результаты
    по датам объединяются через OR.
    """
    from rateplans.models import RatePlan, RatePlanUnit
    from units.models import Unit

    unit_ids = list(unit_ids)
    if not unit_ids:
        return {}

    all_dates = []
    current = start_date
    while current <= end_date:
        all_dates.append(current.isoformat())
        current += timedelta(days=1)

    result = {uid: {date_iso: False for date_iso in all_dates} for uid in unit_ids}

    units_by_id = {u.id: u for u in Unit.objects.filter(id__in=unit_ids)}
    rate_plan_ids = RatePlanUnit.objects.filter(unit_id__in=unit_ids).values_list(
        'rate_plan_id', flat=True
    ).distinct()

    for rate_plan in RatePlan.objects.filter(id__in=rate_plan_ids, is_active=True):
        attached_unit_ids = RatePlanUnit.objects.filter(
            rate_plan=rate_plan, unit_id__in=unit_ids
        ).values_list('unit_id', flat=True)
        relevant_units = [units_by_id[uid] for uid in attached_unit_ids]
        if not relevant_units:
            continue

        calendar = rate_plan.get_calendar_bulk(relevant_units, start_date, end_date)
        for unit_id, days in calendar.items():
            for date_iso, day in days.items():
                if day['price'] is not None and not day['sales_closed']:
                    result[unit_id][date_iso] = True

    return result
