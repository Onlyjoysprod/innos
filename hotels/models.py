import os
import shutil
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from core.constants import INHERIT_FROM_OWNER_FIELDS, LANGUAGE_CHOICES, PROPERTY_TYPE_CHOICES
from core.tz import validate_timezone_name
from core.utils import absolute_media_url
from core.validators import validate_phone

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

    # Локализация — пусто означает "наследовать от владельца" (см.
    # get_effective()); переопределяются только объекты в другом регионе,
    # чем основной у владельца. Валюта сюда не входит — она едина на весь
    # аккаунт (accounts.User.currency), переопределения на отеле нет.
    timezone = models.CharField(
        max_length=50, null=True, blank=True, validators=[validate_timezone_name],
        verbose_name='Часовой пояс',
        help_text='Пусто — наследуется от владельца. Задайте, только если отель физически '
                   'находится в другом часовом поясе.'
    )
    language = models.CharField(
        max_length=10, choices=LANGUAGE_CHOICES, null=True, blank=True, verbose_name='Язык',
        help_text='Пусто — наследуется от владельца.'
    )

    # Заезд/выезд — пусто означает "наследовать от владельца".
    check_in_time = models.TimeField(
        null=True, blank=True, verbose_name='Время заезда',
        help_text='Пусто — наследуется от владельца.'
    )
    check_out_time = models.TimeField(
        null=True, blank=True, verbose_name='Время выезда',
        help_text='Пусто — наследуется от владельца.'
    )

    # Контакты и адрес
    phone = models.CharField(
        max_length=20, blank=True, null=True, validators=[validate_phone], verbose_name='Телефон'
    )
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

    # Дети — переопределяет User для всех юнитов/категорий этого отеля, если
    # задано (пусто — наследуется дальше вверх по цепочке, см.
    # bookings.utils.get_effective_child_settings). Единый диапазон: младше
    # age_from — бесплатно, age_from..age_to включительно — по детской цене,
    # старше age_to — как взрослый. age_from=0 — бесплатного размещения нет.
    child_price_age_from = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст от (лет)',
        help_text='Пусто — наследовать с профиля владельца. Младше этого возраста — бесплатно. '
                   '0 — бесплатного размещения нет, детская цена с рождения.'
    )
    child_price_age_to = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст до (лет, включительно)'
    )

    class Meta:
        db_table = 'hotels'
        verbose_name = 'Отель'
        verbose_name_plural = 'Отели'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

    def clean(self):
        from core.utils import validate_child_age_settings
        validate_child_age_settings(self.child_price_age_from, self.child_price_age_to)

    def get_effective(self, field_name):
        """
        Значение поля с учётом наследования от владельца — для timezone/
        language/check_in_time/check_out_time (INHERIT_FROM_OWNER_FIELDS):
        собственное значение, если задано, иначе — accounts.User того же
        владельца (у него эти поля обязательны, поэтому итог никогда не
        будет пустым). Для остальных полей — просто собственное значение.
        """
        value = getattr(self, field_name)
        if value is None and field_name in INHERIT_FROM_OWNER_FIELDS:
            return getattr(self.user, field_name)
        return value

    @property
    def logo_url(self) -> str | None:
        upload = self.uploads.filter(is_logo=True).first()
        return absolute_media_url(upload.file) if upload and upload.file else None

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


class ManagerHotelAccess(models.Model):
    """
    Разрешение конкретному менеджеру работать с конкретным отелем — доступ
    к отелю даёт доступ и ко всем его юнитам (см. User.get_accessible_units()
    в accounts/models.py). Имеет смысл только когда у менеджера включён
    User.restrict_to_assigned_locations — иначе (по умолчанию) менеджер и
    так видит все отели своего владельца, вне зависимости от этой таблицы.
    """
    manager = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='hotel_access', verbose_name='Менеджер'
    )
    hotel = models.ForeignKey(
        Hotel, on_delete=models.CASCADE, related_name='manager_access', verbose_name='Отель'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'manager_hotel_access'
        verbose_name = 'Доступ менеджера к отелю'
        verbose_name_plural = 'Доступы менеджеров к отелям'
        unique_together = ('manager', 'hotel')

    def __str__(self):
        return f'{self.manager.username} → {self.hotel.name}'

    def clean(self):
        if self.manager_id and self.manager.role != 'manager':
            raise ValidationError({'manager': _('Доступ можно выдать только пользователю с ролью manager')})
        if self.manager_id and self.hotel_id and self.manager.account_owner_id != self.hotel.user_id:
            raise ValidationError(_('Менеджер должен принадлежать тому же владельцу, что и отель'))

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
