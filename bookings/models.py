from django.db import models
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

User = get_user_model()


class Guest(models.Model):
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='guests',
        verbose_name='Добавлен пользователем'
    )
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
        """Возвращает полное имя гостя"""
        return f"{self.last_name} {self.first_name}".strip()


class Booking(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Ожидает подтверждения'),
        ('confirmed', 'Подтверждено'),
        ('canceled', 'Отменено'),
        ('completed', 'Завершено'),
    ]

    room = models.ForeignKey(
        'hotels.Room',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bookings',
        verbose_name='Номер отеля'
    )
    apartment = models.ForeignKey(
        'apartments.Apartment',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bookings',
        verbose_name='Апартаменты'
    )
    guest = models.ForeignKey(
        Guest,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='bookings',
        verbose_name='Гость'
    )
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
                condition=(
                        models.Q(room__isnull=False) | models.Q(apartment__isnull=False)
                ),
                name='booking_has_room_or_apartment'
            ),
            models.CheckConstraint(
                condition=models.Q(check_out__gt=models.F('check_in')),
                name='check_out_after_check_in'
            )
        ]

    def __str__(self):
        if self.room:
            return f"Бронь #{self.id} - {self.room.name}"
        elif self.apartment:
            return f"Бронь #{self.id} - {self.apartment.name}"
        return f"Бронь #{self.id}"

    def clean(self):
        if self.room and self.apartment:
            raise ValidationError('Нельзя указать и номер, и апартаменты одновременно')
        if not self.room and not self.apartment:
            raise ValidationError('Необходимо указать номер или апартаменты')

    def save(self, *args, **kwargs):
        self.full_clean()
        if not self.total_price:
            self.total_price = self.calculate_total_price()
        super().save(*args, **kwargs)

    def get_bookable_object(self):
        return self.room or self.apartment

    def calculate_total_price(self):
        from .utils import calculate_price_for_period
        bookable = self.get_bookable_object()
        if bookable:
            return calculate_price_for_period(bookable, self.check_in, self.check_out)
        return 0


class BookingGuest(models.Model):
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
        return f"{self.guest} ({self.booking})"


class BookingService(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='booking_services')
    service = models.ForeignKey('services.Service', on_delete=models.CASCADE, related_name='booking_services')
    quantity = models.PositiveIntegerField(default=1, verbose_name='Количество')
    price_at_booking = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена на момент бронирования')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking_services'
        verbose_name = 'Услуга бронирования'
        verbose_name_plural = 'Услуги бронирования'
        unique_together = ('booking', 'service')

    def __str__(self):
        return f"{self.service.name} x{self.quantity} ({self.booking})"