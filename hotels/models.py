import os
import shutil
from django.db import models
from django.contrib.auth import get_user_model
from services.models import Service

User = get_user_model()


class Hotel(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='hotels')
    name = models.CharField(max_length=255, verbose_name='Название отеля')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    address = models.CharField(max_length=500, verbose_name='Адрес')
    city = models.CharField(max_length=100, verbose_name='Город')
    country = models.CharField(max_length=100, verbose_name='Страна')
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name='Телефон')
    email = models.EmailField(blank=True, null=True, verbose_name='Email')
    website = models.URLField(blank=True, null=True, verbose_name='Сайт')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'hotels'
        verbose_name = 'Отель'
        verbose_name_plural = 'Отели'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        """При удалении отеля удаляем все его изображения и папку"""
        self._delete_media_folder()
        super().delete(*args, **kwargs)

    def _delete_media_folder(self):
        """Удаляет папку с изображениями отеля"""
        try:
            folder_path = os.path.join('media', 'users', str(self.user_id), 'hotels', str(self.id))
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
        except Exception:
            pass


class Room(models.Model):
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='rooms')
    name = models.CharField(max_length=255, verbose_name='Название номера')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    capacity = models.PositiveIntegerField(default=1, verbose_name='Вместимость (человек)')
    is_available = models.BooleanField(default=True, verbose_name='Доступен')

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
        db_table = 'rooms'
        verbose_name = 'Номер'
        verbose_name_plural = 'Номера'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.hotel.name})"

    def delete(self, *args, **kwargs):
        """При удалении номера удаляем все его изображения и папку"""
        self._delete_media_folder()
        super().delete(*args, **kwargs)

    def _delete_media_folder(self):
        """Удаляет папку с изображениями номера"""
        try:
            folder_path = os.path.join('media', 'users', str(self.hotel.user_id), 'rooms', str(self.id))
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
        except Exception:
            pass


class RoomService(models.Model):
    """
    Услуга, привязанная к конкретному номеру
    """
    room = models.ForeignKey(
        Room,
        on_delete=models.CASCADE,
        related_name='room_services',
        verbose_name='Номер'
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='rooms',
        verbose_name='Услуга'
    )
    is_available = models.BooleanField(default=True, verbose_name='Доступна')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'room_services'
        unique_together = ('room', 'service')
        verbose_name = 'Услуга номера'
        verbose_name_plural = 'Услуги номеров'

    def __str__(self):
        return f"{self.room.name} - {self.service.name}"


class RoomPrice(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='prices')
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена за ночь')
    is_active = models.BooleanField(default=True, verbose_name='Активна')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'room_prices'
        verbose_name = 'Цена номера'
        verbose_name_plural = 'Цены номеров'
        ordering = ['start_date']
        constraints = [
            models.UniqueConstraint(
                fields=['room', 'start_date', 'end_date'],
                name='unique_room_price_period'
            )
        ]

    def __str__(self):
        return f"{self.room.name}: {self.price} ({self.start_date} - {self.end_date})"
