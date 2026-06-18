# services/models.py

from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


class Service(models.Model):
    """
    Универсальная услуга
    """
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='services',
        verbose_name='Владелец'
    )

    apartment = models.ForeignKey(
        'apartments.Apartment',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='services',
        verbose_name='Апартаменты'
    )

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
        if self.apartment:
            return f"{self.name} (Апартаменты: {self.apartment.name})"
        return f"{self.name} (Общая услуга)"