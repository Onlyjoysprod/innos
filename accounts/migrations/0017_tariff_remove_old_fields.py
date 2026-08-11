import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0016_backfill_tariff_plan'),
    ]

    operations = [
        migrations.AlterField(
            model_name='tariff',
            name='plan',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='tariffs', to='accounts.tariffplan', verbose_name='План'),
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='is_trial',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_hotels',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_managers',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_sales_channels',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_services',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_units',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='max_widgets',
        ),
        migrations.RemoveField(
            model_name='tariff',
            name='plan_group',
        ),
    ]
