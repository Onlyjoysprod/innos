import os
import shutil
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.contrib.auth import get_user_model
from core.constants import CURRENCY_CHOICES, LANGUAGE_CHOICES, PROPERTY_TYPE_CHOICES
from core.tz import validate_timezone_name

User = get_user_model()


class Hotel(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='hotels')
    name = models.CharField(max_length=255, verbose_name='Название отеля')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    property_type = models.CharField(
        max_length=20, choices=PROPERTY_TYPE_CHOICES, default='hotel', verbose_name='Тип объекта размещения'
    )
    star_rating = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        verbose_name='Звёздность'
    )
    website = models.URLField(blank=True, null=True, verbose_name='Сайт')

    # Локализация/финансы
    timezone = models.CharField(
        max_length=50, default='Europe/Moscow', validators=[validate_timezone_name],
        verbose_name='Часовой пояс'
    )
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='RUB', verbose_name='Валюта')
    language = models.CharField(max_length=10, choices=LANGUAGE_CHOICES, default='ru', verbose_name='Язык')

    # Заезд/выезд
    check_in_time = models.TimeField(default='14:00:00', verbose_name='Время заезда')
    check_out_time = models.TimeField(default='12:00:00', verbose_name='Время выезда')

    # Контакты и адрес
    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name='Телефон')
    email = models.EmailField(blank=True, null=True, verbose_name='Email')
    country = models.CharField(max_length=100, verbose_name='Страна')
    postal_code = models.CharField(max_length=20, blank=True, null=True, verbose_name='Индекс')
    city = models.CharField(max_length=100, verbose_name='Город')
    address = models.CharField(max_length=500, verbose_name='Адрес')
    city_latin = models.CharField(max_length=100, blank=True, null=True, verbose_name='Город (латиницей)')
    address_latin = models.CharField(max_length=500, blank=True, null=True, verbose_name='Адрес (латиницей)')
    latitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, verbose_name='Широта'
    )
    longitude = models.DecimalField(
        max_digits=9, decimal_places=6, null=True, blank=True, verbose_name='Долгота'
    )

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

    @property
    def logo_url(self):
        upload = self.uploads.filter(is_logo=True).first()
        return upload.file.url if upload and upload.file else None

    def delete(self, *args, **kwargs):
        """При удалении отеля удаляем все его изображения и папку"""
        self._delete_media_folder()
        super().delete(*args, **kwargs)

    def _delete_media_folder(self):
        """
        Удаляет папку с изображениями отеля разом — это ускоряющая
        оптимизация только для локального диска, не источник истины: при
        каскадном удалении каждый Upload и так корректно почистит свой файл
        через pre_delete-сигнал (uploads/signals.py). На нелокальном
        хранилище (S3 и т.п.) "директорий" в этом смысле не существует —
        просто пропускаем, сигнал по каждому файлу отработает сам.
        """
        from django.core.files.storage import default_storage, FileSystemStorage
        if not isinstance(default_storage, FileSystemStorage):
            return
        try:
            folder_path = os.path.join('media', 'users', str(self.user_id), 'hotels', str(self.id))
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
        except Exception:
            pass
