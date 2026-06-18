from django.db import models
from accounts.models import User


class Hotel(models.Model):
    """
    Отель, принадлежащий пользователю
    """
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


class Room(models.Model):
    """
    Номер в отеле
    """
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='rooms')
    name = models.CharField(max_length=255, verbose_name='Название номера')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    price_per_night = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена за ночь')
    capacity = models.PositiveIntegerField(default=1, verbose_name='Вместимость (человек)')
    is_available = models.BooleanField(default=True, verbose_name='Доступен')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rooms'
        verbose_name = 'Номер'
        verbose_name_plural = 'Номера'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.hotel.name})"


class Service(models.Model):
    """
    Услуга, доступная в отеле
    """
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='services')
    name = models.CharField(max_length=255, verbose_name='Название услуги')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Цена')
    is_active = models.BooleanField(default=True, verbose_name='Активна')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'services'
        verbose_name = 'Услуга'
        verbose_name_plural = 'Услуги'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class RoomService(models.Model):
    """
    Связь между номером и услугой (многие ко многим с доп. полями)
    """
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='room_services')
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='room_services')
    is_available = models.BooleanField(default=True, verbose_name='Доступна')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'room_services'
        unique_together = ('room', 'service')
        verbose_name = 'Услуга номера'
        verbose_name_plural = 'Услуги номеров'

    def __str__(self):
        return f"{self.room.name} - {self.service.name}"
