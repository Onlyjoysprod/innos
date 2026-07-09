import os
import shutil
from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


class Apartment(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='apartments',
        verbose_name='Владелец'
    )
    name = models.CharField(max_length=255, verbose_name='Название апартаментов')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    address = models.CharField(max_length=500, verbose_name='Адрес')
    city = models.CharField(max_length=100, verbose_name='Город')
    country = models.CharField(max_length=100, verbose_name='Страна')
    capacity = models.PositiveIntegerField(default=1, verbose_name='Вместимость (человек)')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    
    check_in_time = models.TimeField(
        default='14:00:00',
        verbose_name='Время заезда'
    )
    check_out_time = models.TimeField(
        default='12:00:00',
        verbose_name='Время выезда'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'apartments'
        verbose_name = 'Апартаменты'
        verbose_name_plural = 'Апартаменты'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        """При удалении апартаментов удаляем все их изображения и папку"""
        self._delete_media_folder()
        super().delete(*args, **kwargs)

    def _delete_media_folder(self):
        """Удаляет папку с изображениями апартаментов"""
        try:
            folder_path = os.path.join('media', 'users', str(self.user_id), 'apartments', str(self.id))
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
        except Exception:
            pass


class ApartmentPrice(models.Model):
    apartment = models.ForeignKey(
        Apartment,
        on_delete=models.CASCADE,
        related_name='prices',
        verbose_name='Апартаменты'
    )
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена за ночь')
    is_active = models.BooleanField(default=True, verbose_name='Активна')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'apartment_prices'
        verbose_name = 'Цена апартаментов'
        verbose_name_plural = 'Цены апартаментов'
        ordering = ['start_date']
        constraints = [
            models.UniqueConstraint(
                fields=['apartment', 'start_date', 'end_date'],
                name='unique_apartment_price_period'
            )
        ]

    def __str__(self):
        return f"{self.apartment.name}: {self.price} ({self.start_date} - {self.end_date})"


class ApartmentService(models.Model):
    """
    Услуга, привязанная к конкретным апартаментам
    """
    apartment = models.ForeignKey(
        Apartment,
        on_delete=models.CASCADE,
        related_name='apartment_services',
        verbose_name='Апартаменты'
    )
    service = models.ForeignKey(
        'services.Service',
        on_delete=models.CASCADE,
        related_name='apartment_services',
        verbose_name='Услуга'
    )
    is_available = models.BooleanField(default=True, verbose_name='Доступна')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'apartment_services'
        unique_together = ('apartment', 'service')
        verbose_name = 'Услуга апартаментов'
        verbose_name_plural = 'Услуги апартаментов'

    def __str__(self):
        return f"{self.apartment.name} - {self.service.name}"