import random

from django.db import migrations


def backfill_booking_number(apps, schema_editor):
    """
    Проставляет booking_number существующим бронированиям тем же способом,
    что и Booking.generate_booking_number() (год + случайные 6 цифр), но
    год берётся из created_at брони, а не текущего — так номер остаётся
    осмысленным для старых записей. Уникальность проверяется и по уже
    сгенерированным в этом прогоне номерам (ещё не в БД), и по существующим.
    """
    Booking = apps.get_model('bookings', 'Booking')
    used = set(
        Booking.objects.exclude(booking_number__isnull=True)
        .exclude(booking_number='')
        .values_list('booking_number', flat=True)
    )
    for booking in Booking.objects.filter(booking_number__isnull=True).iterator():
        year = booking.created_at.year if booking.created_at else booking.id
        for _ in range(50):
            candidate = f'BK-{year}-{random.randint(0, 999999):06d}'
            if candidate not in used:
                used.add(candidate)
                booking.booking_number = candidate
                booking.save(update_fields=['booking_number'])
                break
        else:
            raise RuntimeError(f'Не удалось сгенерировать уникальный номер брони для booking id={booking.id}')


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('bookings', '0012_booking_booking_number'),
    ]

    operations = [
        migrations.RunPython(backfill_booking_number, noop_reverse),
    ]
