# services/utils.py

from decimal import Decimal
from units.models import UnitService


def get_unit_services_breakdown(unit, rate_plan=None):
    """
    Услуги единицы, разбитые на:
    - included — ничего не стоят гостю: либо входят в выбранный тариф
      (rate_plan.included_services), либо у услуги нулевая цена (бесплатные
      услуги юнита вроде Wi-Fi показываются как оказываемые всегда, вне
      зависимости от тарифа).
    - optional — платные услуги юнита, не входящие в тариф — можно докупить
      отдельно при бронировании (стоимость * кол-во суток брони).

    Услуга должна быть подключена к юниту (UnitService), чтобы вообще быть
    применимой к брони этого юнита — включение услуги в тариф само по себе
    не даёт её этому юниту, если она физически не подключена к нему.
    """
    unit_services = UnitService.objects.filter(unit=unit, is_available=True).select_related('service')
    included_ids = set(rate_plan.included_services.values_list('id', flat=True)) if rate_plan else set()

    included = []
    optional = []
    for us in unit_services:
        service = us.service
        if service.id in included_ids or service.price == 0:
            included.append(service)
        else:
            optional.append(service)
    return {'included': included, 'optional': optional}


def attach_included_and_free_services(booking):
    """
    Автоматически подключает к брони услуги, которые ничего не стоят гостю:
    бесплатные услуги юнита (price=0) и услуги, входящие в выбранный тариф
    (rate_plan.included_services), с price_at_booking=0. Не создаёт дублей.
    """
    from bookings.models import BookingService

    breakdown = get_unit_services_breakdown(booking.unit, booking.rate_plan)
    nights = (booking.check_out - booking.check_in).days
    for service in breakdown['included']:
        BookingService.objects.get_or_create(
            booking=booking, service=service,
            defaults={'quantity': nights, 'price_at_booking': 0},
        )


def attach_additional_services(booking, services):
    """
    Подключает дополнительные (платные, не входящие в тариф) услуги к брони,
    выбранные гостем/владельцем при бронировании — стоимость каждой умножается
    на кол-во суток брони и добавляется к total_price. Услуги, уже
    подключённые к брони (например как включённые в тариф), пропускаются.
    """
    from bookings.models import BookingService

    nights = (booking.check_out - booking.check_in).days
    added_total = Decimal('0')
    for service in services:
        if BookingService.objects.filter(booking=booking, service=service).exists():
            continue
        BookingService.objects.create(
            booking=booking, service=service, quantity=nights, price_at_booking=service.price
        )
        added_total += service.price * nights

    if added_total:
        booking.total_price += added_total
        booking.save(update_fields=['total_price'])
