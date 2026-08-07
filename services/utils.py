# services/utils.py

from decimal import Decimal
from units.models import UnitService, CategoryService


def get_effective_unit_services(unit):
    """
    Эффективный список услуг юнита — объединение услуг, подключённых
    напрямую к юниту (UnitService), и услуг, подключённых к его категории
    (CategoryService, если у юнита есть category), с дедупом по услуге.

    Запись на уровне ЮНИТА для конкретной услуги всегда побеждает запись на
    уровне КАТЕГОРИИ для той же услуги — в обе стороны: юнит может явно
    ВКЛЮЧИТЬ услугу, отключённую (is_available=False) на уровне категории,
    и точно так же явно ОТКЛЮЧИТЬ услугу, включённую на уровне категории.
    Если на уровне юнита для услуги записи вообще нет — действует значение
    категории. Услуга, не упомянутая ни на одном из двух уровней, в
    результат не попадает вовсе (как если бы юнит был не подключён к ней).

    Возвращает {service_id: {'service': Service, 'is_available': bool,
    'source': 'unit'|'category'}} — source говорит, какой уровень определил
    ИТОГОВОЕ значение (для 'unit' категория могла иметь другую запись той же
    услуги, но она была переопределена).
    """
    result = {}
    if unit.category_id:
        for cs in CategoryService.objects.filter(category_id=unit.category_id).select_related('service'):
            result[cs.service_id] = {'service': cs.service, 'is_available': cs.is_available, 'source': 'category'}
    for us in UnitService.objects.filter(unit=unit).select_related('service'):
        result[us.service_id] = {'service': us.service, 'is_available': us.is_available, 'source': 'unit'}
    return result


def get_unit_services_breakdown(unit, rate_plan=None):
    """
    Услуги единицы, разбитые на:
    - included — ничего не стоят гостю: объединение (а) rate_plan.included_services
      напрямую (стоимость услуги игнорируется, при брони подключается с
      price_at_booking=0) и (б) бесплатных (price=0) услуг, эффективно
      подключённых к юниту (см. get_effective_unit_services — юнит + его
      категория, вроде бесплатного Wi-Fi). Дедуп по id услуги.
    - optional — платные (price>0) услуги, эффективно подключённые к юниту,
      не входящие в included — можно докупить отдельно при бронировании
      (стоимость * кол-во суток брони).

    Подключённость к юниту/категории (get_effective_unit_services,
    is_available=True) — обязательное предусловие ТОЛЬКО для optional.
    Услуга из rate_plan.included_services не требует отдельного подключения
    к юниту/категории — «включено в тариф» само по себе достаточно (это
    услуги, уже оплаченные в стоимости проживания, а не докупаемые доп.
    услуги вроде UnitService/CategoryService).
    """
    included_by_id = {}
    if rate_plan:
        for service in rate_plan.included_services.all():
            included_by_id[service.id] = service

    optional = []
    for entry in get_effective_unit_services(unit).values():
        service, is_available = entry['service'], entry['is_available']
        if not is_available or service.id in included_by_id:
            continue
        if service.price == 0:
            included_by_id[service.id] = service
        else:
            optional.append(service)
    return {'included': list(included_by_id.values()), 'optional': optional}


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
