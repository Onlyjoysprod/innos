# Generated manually (data migration)

from django.db import migrations


def copy_flags_and_rename_mode(apps, schema_editor):
    RatePlanPeriod = apps.get_model('rateplans', 'RatePlanPeriod')
    RatePlanRestriction = apps.get_model('rateplans', 'RatePlanRestriction')
    RatePlan = apps.get_model('rateplans', 'RatePlan')

    for period in RatePlanPeriod.objects.all():
        RatePlanRestriction.objects.create(
            rate_plan_unit_id=period.rate_plan_unit_id,
            start_date=period.start_date,
            end_date=period.end_date,
            sales_closed=period.sales_closed,
            checkin_closed=period.checkin_closed,
            early_checkin_allowed=period.early_checkin_allowed,
            late_checkout_allowed=period.late_checkout_allowed,
        )

    # Под старой моделью ранний заезд/поздний выезд были доступны для ЛЮБОГО
    # тарифа по умолчанию (доступность решал только флаг на периоде, который
    # по умолчанию был True) — новая модель требует явного early_checkin_enabled/
    # late_checkout_enabled на тарифе. Чтобы не сломать поведение уже
    # существующих (до этой миграции) тарифов — включаем оба флага всем им;
    # новые тарифы, создаваемые после миграции, получат новый default (False).
    RatePlan.objects.update(early_checkin_enabled=True, late_checkout_enabled=True)
    RatePlan.objects.filter(early_checkin_mode='manual').update(early_checkin_mode='fixed')
    RatePlan.objects.filter(late_checkout_mode='manual').update(late_checkout_mode='fixed')


class Migration(migrations.Migration):

    dependencies = [
        ('rateplans', '0004_split_restrictions_and_manager_access'),
    ]

    operations = [
        migrations.RunPython(copy_flags_and_rename_mode, migrations.RunPython.noop),
    ]
