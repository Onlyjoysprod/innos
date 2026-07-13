# Generated manually — drops the 4 flag columns from RatePlanPeriod now that
# 0005 has copied their values into RatePlanRestriction.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('rateplans', '0005_copy_period_flags_to_restriction'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='rateplanperiod',
            name='checkin_closed',
        ),
        migrations.RemoveField(
            model_name='rateplanperiod',
            name='early_checkin_allowed',
        ),
        migrations.RemoveField(
            model_name='rateplanperiod',
            name='late_checkout_allowed',
        ),
        migrations.RemoveField(
            model_name='rateplanperiod',
            name='sales_closed',
        ),
    ]
