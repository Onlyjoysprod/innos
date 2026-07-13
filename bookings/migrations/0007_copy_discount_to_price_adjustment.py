# Generated manually (data migration) — copies existing discount_percent
# values into the new price_adjustment_type/price_adjustment_value fields
# (same sign convention, percent-only under the old field) before dropping it.

from django.db import migrations
from django.db.models import F


def copy_discount_to_adjustment(apps, schema_editor):
    Booking = apps.get_model('bookings', 'Booking')
    Booking.objects.exclude(discount_percent=0).update(
        price_adjustment_type='percent', price_adjustment_value=F('discount_percent')
    )


class Migration(migrations.Migration):

    dependencies = [
        ('bookings', '0006_price_adjustment_unification'),
    ]

    operations = [
        migrations.RunPython(copy_discount_to_adjustment, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='booking',
            name='discount_percent',
        ),
    ]
