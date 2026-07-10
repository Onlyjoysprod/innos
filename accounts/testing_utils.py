# accounts/testing_utils.py
"""
Общие хелперы для тестов (accounts/bookings/payments/dashboard/hotels/...).
Не является тестовым модулем сам по себе (не начинается на test_*),
поэтому раннер Django его не подбирает как набор тестов.
"""
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from PIL import Image

from accounts.models import Tariff

User = get_user_model()


def make_test_image(name='test.png', fmt='PNG', size=(2, 2)):
    """
    Настоящий декодируемый PNG в памяти (а не просто magic bytes) — нужен
    для тестов загрузки, т.к. Upload теперь проверяет содержимое файла
    через PIL, а не только расширение/сигнатуру.
    """
    buf = io.BytesIO()
    Image.new('RGB', size, color=(255, 0, 0)).save(buf, format=fmt)
    buf.seek(0)
    buf.name = name
    return buf


def make_tariff(name, **kwargs):
    defaults = dict(
        is_active=True, is_for_all=True, is_trial=False,
        duration_days=30, price=0,
        max_hotels=5, max_units=50, max_services=50,
    )
    defaults.update(kwargs)
    tariff, _ = Tariff.objects.get_or_create(name=name, defaults=defaults)
    return tariff


def make_trial_tariff():
    return make_tariff('__test_trial__', is_trial=True, duration_days=7, price=0)


def create_active_user(username, tariff=None, **extra):
    """Пользователь с активной подпиской (по умолчанию — пробный тариф)."""
    tariff = tariff or make_trial_tariff()
    password = extra.pop('password', 'TestPass123!')
    email = extra.pop('email', f'{username}@test.local')
    user = User.objects.create_user(username=username, email=email, password=password, is_active=True)
    user.tariff = tariff
    user.subscription_expires_at = timezone.now() + timedelta(days=tariff.duration_days)
    for key, value in extra.items():
        setattr(user, key, value)
    user.save()
    return user


def create_manager_user(owner, username, **extra):
    """Менеджер, привязанный к аккаунту owner (свой логин, чужие данные через effective_owner)."""
    password = extra.pop('password', 'TestPass123!')
    email = extra.pop('email', f'{username}@test.local')
    user = User.objects.create_user(username=username, email=email, password=password, is_active=True)
    user.account_owner = owner
    user.role = 'manager'
    for key, value in extra.items():
        setattr(user, key, value)
    user.save()
    return user


def make_rate_plan(owner, unit, name=None, **rate_plan_kwargs):
    """
    Тариф (RatePlan, price_mode=manual по умолчанию) + подключение к юниту
    (RatePlanUnit), без цены на период — для тестов, которым нужен "пустой"
    календарь (например, проверка на "не продаётся"). available_front_desk=True
    по умолчанию, чтобы тариф сразу был выбираем при обычном создании брони.
    """
    from rateplans.models import RatePlan, RatePlanUnit
    defaults = dict(price_mode='manual', available_front_desk=True)
    defaults.update(rate_plan_kwargs)
    rate_plan = RatePlan.objects.create(
        owner=owner, name=name or f'__test_rate_plan_{unit.id}__', **defaults
    )
    RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)
    return rate_plan


def add_rate_plan_period(rate_plan, unit, start_date, end_date, price=None, **period_kwargs):
    """Добавляет период цены к уже подключённому (rate_plan, unit)."""
    from rateplans.models import RatePlanUnit, RatePlanPeriod
    rate_plan_unit = RatePlanUnit.objects.get(rate_plan=rate_plan, unit=unit)
    return RatePlanPeriod.objects.create(
        rate_plan_unit=rate_plan_unit, start_date=start_date, end_date=end_date, price=price, **period_kwargs
    )


def make_rate_plan_with_price(owner, unit, start_date, end_date, price, name=None, **rate_plan_kwargs):
    """
    Тариф + подключение к юниту + цена на период — замена прежнему
    UnitPrice.objects.create(...) в тестах, когда весь календарь состоит
    из одного периода.
    """
    rate_plan = make_rate_plan(owner, unit, name=name, **rate_plan_kwargs)
    add_rate_plan_period(rate_plan, unit, start_date, end_date, price=price)
    return rate_plan


def create_frozen_user(username, **extra):
    """Пользователь без активной подписки (для проверки HasActiveSubscription)."""
    password = extra.pop('password', 'TestPass123!')
    email = extra.pop('email', f'{username}@test.local')
    user = User.objects.create_user(username=username, email=email, password=password, is_active=True)
    user.tariff = None
    user.subscription_expires_at = None
    for key, value in extra.items():
        setattr(user, key, value)
    user.save()
    return user
