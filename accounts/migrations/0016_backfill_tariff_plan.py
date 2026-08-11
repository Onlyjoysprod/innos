from django.db import migrations

# Группировка тарифов, засеянных accounts/management/commands/seed_all.py на
# момент написания этой миграции — три варианта длительности одного плана
# делят один TariffPlan. Любой тариф вне этого списка (кастомный,
# созданный вручную, тестовый мусор вроде __test_trial__) получает свой
# собственный план 1:1 под своим именем — данные не теряются, просто не
# группируются задним числом без явного решения администратора.
KNOWN_PLAN_GROUPS = {
    'Пробный': 'Пробный',
    'Базовый 1 месяц': 'Базовый',
    'Базовый 6 месяцев': 'Базовый',
    'Базовый 12 месяцев': 'Базовый',
    'Бизнес 1 месяц': 'Бизнес',
    'Бизнес 6 месяцев': 'Бизнес',
    'Бизнес 12 месяцев': 'Бизнес',
}

PLAN_DESCRIPTIONS = {
    'Пробный': 'Пробный период на 7 дней',
    'Базовый': 'Для небольших отелей',
    'Бизнес': 'Для крупных сетей отелей',
}


def backfill_tariff_plan(apps, schema_editor):
    Tariff = apps.get_model('accounts', 'Tariff')
    TariffPlan = apps.get_model('accounts', 'TariffPlan')

    # Лимиты нового плана берутся с ПЕРВОГО встреченного тарифа группы —
    # на момент написания у всех вариантов одного плана они и так совпадают
    # (проверено на dev-БД). Если когда-то это окажется не так, миграция
    # молча возьмёт значения первого варианта, а не упадёт — это разовый
    # перенос существующих данных, не runtime-инвариант.
    plans_by_name = {}
    for tariff in Tariff.objects.all().order_by('id'):
        plan_name = KNOWN_PLAN_GROUPS.get(tariff.name, tariff.name)
        plan = plans_by_name.get(plan_name)
        if plan is None:
            plan = TariffPlan.objects.create(
                name=plan_name,
                description=PLAN_DESCRIPTIONS.get(plan_name),
                max_hotels=tariff.max_hotels,
                max_units=tariff.max_units,
                max_services=tariff.max_services,
                max_managers=tariff.max_managers,
                max_sales_channels=tariff.max_sales_channels,
                max_widgets=tariff.max_widgets,
                is_trial=tariff.is_trial,
            )
            plans_by_name[plan_name] = plan
        tariff.plan_id = plan.id
        tariff.save(update_fields=['plan'])


def unlink_and_delete_plans(apps, schema_editor):
    """Откат содержательно необратим (планы объединяли по имени) — просто отвязываем и чистим созданное."""
    Tariff = apps.get_model('accounts', 'Tariff')
    TariffPlan = apps.get_model('accounts', 'TariffPlan')
    Tariff.objects.update(plan=None)
    TariffPlan.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0015_tariffplan_remove_tariff_is_trial_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill_tariff_plan, unlink_and_delete_plans),
    ]
