# Generated manually (data migration) — copies existing discount_percent
# values into the new price_adjustment_type/price_adjustment_value fields
# before dropping it.

from django.db import migrations
from django.db.models import F


def copy_discount_to_adjustment(apps, schema_editor):
    Payment = apps.get_model('payments', 'Payment')
    Payment.objects.exclude(discount_percent=0).update(
        price_adjustment_type='percent', price_adjustment_value=F('discount_percent')
    )


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0007_price_adjustment_unification'),
    ]

    operations = [
        migrations.RunPython(copy_discount_to_adjustment, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='payment',
            name='discount_percent',
        ),
    ]
