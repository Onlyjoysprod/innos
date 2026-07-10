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
