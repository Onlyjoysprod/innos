from django.db import models
from django.contrib.auth.models import AbstractUser


class Tariff(models.Model):
    """
    Тариф пользователя (владельца отеля)
    """
    name = models.CharField(max_length=100, verbose_name='Название тарифа')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')

    # Ограничения
    max_hotels = models.PositiveIntegerField(default=1, verbose_name='Максимум отелей')
    max_rooms = models.PositiveIntegerField(default=10, verbose_name='Максимум номеров')
    max_services = models.PositiveIntegerField(default=20, verbose_name='Максимум услуг')

    # Дополнительные возможности
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    monthly_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Цена в месяц')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tariffs'
        verbose_name = 'Тариф'
        verbose_name_plural = 'Тарифы'

    def __str__(self):
        return f"{self.name} (отелей: {self.max_hotels}, номеров: {self.max_rooms})"


class User(AbstractUser):
    """
    Кастомная модель пользователя (владелец отеля)
    """
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name='Телефон')
    avatar = models.URLField(blank=True, null=True, verbose_name='Аватар')
    company_name = models.CharField(max_length=255, blank=True, null=True, verbose_name='Название компании')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата регистрации')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата обновления')

    tariff = models.ForeignKey(
        Tariff,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Тариф',
        related_name='users'
    )

    class Meta:
        db_table = 'users'
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.username
