from django.db import migrations, models


class Migration(migrations.Migration):
    """
    Финализирует booking_number: убирает временный null=True из 0012 —
    к этому моменту 0013 уже проставила номер каждой существующей записи.
    """

    dependencies = [
        ('bookings', '0013_backfill_booking_number'),
    ]

    operations = [
        migrations.AlterField(
            model_name='booking',
            name='booking_number',
            field=models.CharField(blank=True, db_index=True, editable=False, help_text='Формат BK-<год>-<6 случайных цифр>, генерируется автоматически при создании. Случайный (не порядковый) специально — чтобы не выдавать реальный объём бронирований по номеру, показанному гостю.', max_length=20, unique=True, verbose_name='Номер брони'),
        ),
    ]
