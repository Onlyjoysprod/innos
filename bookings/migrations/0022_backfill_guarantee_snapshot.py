from django.db import migrations


def backfill_guarantee_snapshot(apps, schema_editor):
    """
    Заполняет guarantee_required/guarantee_amount для уже существующих
    броней по ТЕКУЩИМ настройкам их rate_plan — то есть воспроизводит
    поведение, которое раньше вычислялось на лету при каждом GET. Начиная с
    этой миграции значение фиксируется и дальше не меняется, даже если
    тариф впоследствии изменят (см. bookings.models.Booking.save()).

    Использует настоящие классы RatePlan и Unit (не historical apps.get_model),
    т.к. нужен метод RatePlan.calculate_guarantee_amount (с first_night/
    price_rounding логикой) — он не трогает схему, изменяемую в этой
    миграции, только читает. Важно: он ожидает настоящий инстанс
    units.models.Unit, а не historical-модель Booking.unit (Django считает
    их разными классами и падает с ValueError при попытке отфильтровать по
    unit= historical-инстансом) — поэтому Unit тоже берём напрямую по pk.
    """
    from rateplans.models import RatePlan
    from units.models import Unit

    Booking = apps.get_model('bookings', 'Booking')
    for booking in Booking.objects.exclude(rate_plan__isnull=True):
        try:
            rate_plan = RatePlan.objects.get(pk=booking.rate_plan_id)
        except RatePlan.DoesNotExist:
            continue
        if rate_plan.guarantee_type != 'prepayment':
            continue
        unit = Unit.objects.get(pk=booking.unit_id)
        booking.guarantee_required = True
        booking.guarantee_amount = rate_plan.calculate_guarantee_amount(
            unit, booking.check_in, booking.total_price
        )
        booking.save(update_fields=['guarantee_required', 'guarantee_amount'])


class Migration(migrations.Migration):

    dependencies = [
        ('bookings', '0021_booking_guarantee_amount_booking_guarantee_required'),
    ]

    operations = [
        migrations.RunPython(backfill_guarantee_snapshot, migrations.RunPython.noop),
    ]
