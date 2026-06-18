from django.db import models
from accounts.models import User
from .utils import calculate_total_price, is_room_available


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
    base_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Базовая цена за ночь'
    )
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


class RoomPrice(models.Model):
    """
    Цена номера на конкретный период
    """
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
        # Проверка, что периоды не пересекаются
        constraints = [
            models.UniqueConstraint(
                fields=['room', 'start_date', 'end_date'],
                name='unique_room_price_period'
            )
        ]

    def __str__(self):
        return f"{self.room.name}: {self.price} ({self.start_date} - {self.end_date})"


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


class Guest(models.Model):
    """
    Модель для хранения данных гостя (клиента)
    Без авторизации, только данные для бронирования
    """
    first_name = models.CharField(max_length=100, verbose_name='Имя')
    last_name = models.CharField(max_length=100, verbose_name='Фамилия')
    email = models.EmailField(verbose_name='Email')
    phone = models.CharField(max_length=20, verbose_name='Телефон')
    passport_number = models.CharField(max_length=20, blank=True, null=True, verbose_name='Номер паспорта')
    comment = models.TextField(blank=True, null=True, verbose_name='Комментарий')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'guests'
        verbose_name = 'Гость'
        verbose_name_plural = 'Гости'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email']),
            models.Index(fields=['phone']),
        ]

    def __str__(self):
        return f"{self.last_name} {self.first_name} ({self.email})"

    def get_full_name(self):
        return f"{self.last_name} {self.first_name}"


class Booking(models.Model):
    """
    Бронирование номера
    """
    STATUS_CHOICES = [
        ('pending', 'Ожидает подтверждения'),
        ('confirmed', 'Подтверждено'),
        ('canceled', 'Отменено'),
        ('completed', 'Завершено'),
    ]

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='bookings')
    check_in = models.DateField(verbose_name='Дата заезда')
    check_out = models.DateField(verbose_name='Дата выезда')
    guests_count = models.PositiveIntegerField(default=1, verbose_name='Количество гостей')
    total_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Итоговая цена')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='Статус')
    comment = models.TextField(blank=True, null=True, verbose_name='Комментарий')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'bookings'
        verbose_name = 'Бронирование'
        verbose_name_plural = 'Бронирования'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(check_out__gt=models.F('check_in')),
                name='check_out_after_check_in'
            )
        ]

    def __str__(self):
        return f"Бронь #{self.id} - {self.room.name} ({self.check_in} - {self.check_out})"

    def save(self, *args, **kwargs):
        """
        Переопределяем save для автоматического расчёта цены
        """
        # Рассчитываем стоимость номера
        from .utils import calculate_total_price
        room_price = calculate_total_price(self.room, self.check_in, self.check_out)

        # Добавляем стоимость услуг, если они уже добавлены и объект сохранён
        services_price = 0
        if self.pk:  # Только если объект уже существует в БД
            try:
                for bs in self.booking_services.all():
                    services_price += bs.price_at_booking * bs.quantity
            except (ValueError, AttributeError):
                pass

        self.total_price = room_price + services_price

        # Сохраняем с обновлённой ценой
        super().save(*args, **kwargs)

    @property
    def main_guest(self):
        """Получить основного гостя"""
        return self.booking_guests.filter(is_main=True).first()

    @property
    def all_guests(self):
        """Получить всех гостей"""
        return [bg.guest for bg in self.booking_guests.all()]

    def add_guest(self, guest_data, is_main=False):
        """
        Добавить гостя к бронированию
        """
        from .models import Guest, BookingGuest

        guest, created = Guest.objects.get_or_create(
            email=guest_data.get('email'),
            defaults={
                'first_name': guest_data.get('first_name'),
                'last_name': guest_data.get('last_name'),
                'phone': guest_data.get('phone'),
                'passport_number': guest_data.get('passport_number', ''),
                'comment': guest_data.get('comment', ''),
            }
        )

        booking_guest, created = BookingGuest.objects.get_or_create(
            booking=self,
            guest=guest,
            defaults={'is_main': is_main}
        )
        return booking_guest

    def add_service(self, service_id, quantity=1):
        """
        Добавить услугу к бронированию
        """
        from .models import Service, BookingService

        service = Service.objects.get(id=service_id)

        booking_service, created = BookingService.objects.get_or_create(
            booking=self,
            service=service,
            defaults={
                'quantity': quantity,
                'price_at_booking': service.price
            }
        )
        if not created:
            booking_service.quantity += quantity
            booking_service.save()
        return booking_service

    def get_total_with_services(self):
        """
        Получить итоговую стоимость с учётом услуг
        """
        total = self.total_price
        for bs in self.booking_services.all():
            total += bs.price_at_booking * bs.quantity
        return total


class BookingGuest(models.Model):
    """
    Гость, привязанный к конкретному бронированию
    (позволяет добавлять несколько гостей на одно бронирование)
    """
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='booking_guests')
    guest = models.ForeignKey(Guest, on_delete=models.CASCADE, related_name='booking_guests')
    is_main = models.BooleanField(default=False, verbose_name='Основной гость')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking_guests'
        verbose_name = 'Гость бронирования'
        verbose_name_plural = 'Гости бронирования'
        unique_together = ('booking', 'guest')

    def __str__(self):
        return f"{self.guest.get_full_name()} ({self.booking})"


class BookingService(models.Model):
    """
    Услуга, добавленная к конкретному бронированию
    """
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='booking_services')
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='booking_services')
    quantity = models.PositiveIntegerField(default=1, verbose_name='Количество')
    price_at_booking = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Цена на момент бронирования'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking_services'
        verbose_name = 'Услуга бронирования'
        verbose_name_plural = 'Услуги бронирования'
        unique_together = ('booking', 'service')

    def __str__(self):
        return f"{self.service.name} x{self.quantity} ({self.booking})"

