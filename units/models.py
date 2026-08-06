# units/models.py

import os
import shutil
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _
from core.constants import INHERIT_FROM_OWNER_FIELDS, LANGUAGE_CHOICES
from core.tz import validate_timezone_name
from core.validators import validate_phone


class Unit(models.Model):
    """
    Бронируемая единица: номер отеля (hotel задан) или самостоятельная
    единица размещения вне отеля (hotel пуст, тогда обязателен owner).

    Общие поля объекта размещения (часовой пояс, время заезда/выезда, адрес
    и т.д.) для единицы отеля берутся у отеля через get_effective() —
    собственные "override"-поля ниже используются только когда hotel пуст.
    Валюта сюда не входит — она едина на весь аккаунт (accounts.User.currency).
    """
    hotel = models.ForeignKey(
        'hotels.Hotel', on_delete=models.CASCADE, null=True, blank=True,
        related_name='units', verbose_name='Отель'
    )
    owner = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, null=True, blank=True,
        related_name='standalone_units', verbose_name='Владелец (для самостоятельной единицы)'
    )
    category = models.ForeignKey(
        'units.UnitCategory', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='units', verbose_name='Категория'
    )

    name = models.CharField(max_length=255, verbose_name='Название')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    adult_capacity = models.PositiveIntegerField(
        default=1, verbose_name='Вместимость взрослых мест',
        help_text='Универсальные места — их может занять как взрослый, так и ребёнок'
    )
    child_capacity = models.PositiveIntegerField(
        default=0, verbose_name='Вместимость детских мест',
        help_text='Только для детей (BookingGuest.child_age) — взрослый гость такое место занять не может'
    )
    area = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True, verbose_name='Площадь (м²)')
    floor = models.IntegerField(null=True, blank=True, verbose_name='Этаж')
    is_active = models.BooleanField(default=True, verbose_name='Активна')

    # Поля-переопределения — задаются и используются только когда hotel пуст.
    star_rating = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)],
        verbose_name='Звёздность'
    )
    timezone = models.CharField(
        max_length=50, null=True, blank=True, validators=[validate_timezone_name], verbose_name='Часовой пояс'
    )
    check_in_time = models.TimeField(null=True, blank=True, verbose_name='Время заезда')
    check_out_time = models.TimeField(null=True, blank=True, verbose_name='Время выезда')
    language = models.CharField(max_length=10, choices=LANGUAGE_CHOICES, null=True, blank=True, verbose_name='Язык')
    website = models.URLField(null=True, blank=True, verbose_name='Сайт')
    phone = models.CharField(
        max_length=20, null=True, blank=True, validators=[validate_phone], verbose_name='Телефон'
    )
    email = models.EmailField(null=True, blank=True, verbose_name='Email')
    country = models.CharField(max_length=100, null=True, blank=True, verbose_name='Страна')
    postal_code = models.CharField(max_length=20, null=True, blank=True, verbose_name='Индекс')
    city = models.CharField(max_length=100, null=True, blank=True, verbose_name='Город')
    address = models.CharField(max_length=500, null=True, blank=True, verbose_name='Адрес')
    city_latin = models.CharField(max_length=100, null=True, blank=True, verbose_name='Город (латиницей)')
    address_latin = models.CharField(max_length=500, null=True, blank=True, verbose_name='Адрес (латиницей)')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name='Широта')
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, verbose_name='Долгота')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Единый список полей-переопределений — используется и в валидации, и в
    # сериализаторе (для effective-значений), чтобы не дублировать список.
    OVERRIDE_FIELDS = [
        'star_rating', 'timezone', 'check_in_time', 'check_out_time', 'language',
        'website', 'phone', 'email', 'country', 'postal_code', 'city', 'address',
        'city_latin', 'address_latin', 'latitude', 'longitude',
    ]

    # Дети — НЕ входят в OVERRIDE_FIELDS: та схема жёстко "Hotel ИЛИ
    # standalone-Unit", а детские настройки — отдельная, независимая цепочка
    # наследования Unit → UnitCategory → Hotel → User (см.
    # bookings.utils.get_effective_child_settings), доступная юниту
    # независимо от того, привязан он к отелю или самостоятельный.
    child_price_age_from = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст от (лет)',
        help_text='Пусто — наследовать с категории/отеля/профиля владельца. Младше этого '
                   'возраста — бесплатно. 0 — бесплатного размещения нет, детская цена с рождения.'
    )
    child_price_age_to = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст до (лет, включительно)'
    )

    class Meta:
        db_table = 'units'
        verbose_name = 'Бронируемая единица'
        verbose_name_plural = 'Бронируемые единицы'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                        models.Q(hotel__isnull=False, owner__isnull=True) |
                        models.Q(hotel__isnull=True, owner__isnull=False)
                ),
                name='unit_hotel_xor_owner'
            ),
        ]

    def __str__(self):
        if self.hotel_id:
            return f"{self.hotel.name} — {self.name}"
        return self.name

    @property
    def user(self):
        """
        Владелец единицы: через отель (если привязана) или напрямую.
        Свойство, а не поле — благодаря этому существующий код на
        hasattr(obj, 'user') (permissions, UploadMixin, фильтры) продолжает
        работать с Unit почти без изменений, как раньше работал с Hotel/Apartment.
        """
        return self.hotel.user if self.hotel_id else self.owner

    @property
    def total_capacity(self):
        return self.adult_capacity + self.child_capacity

    def get_effective(self, field_name):
        """
        Значение поля с учётом наследования: для единицы отеля — через
        Hotel.get_effective() (тот сам падает на владельца, если у отеля не
        задано); для самостоятельной единицы — собственное значение, а для
        timezone/language/check_in_time/check_out_time (INHERIT_FROM_OWNER_FIELDS),
        если не задано явно — напрямую от владельца.
        """
        if self.hotel_id:
            return self.hotel.get_effective(field_name)
        value = getattr(self, field_name)
        if value is None and field_name in INHERIT_FROM_OWNER_FIELDS:
            return getattr(self.owner, field_name)
        return value

    def get_effective_uploads(self):
        """
        Медиа единицы: собственные, либо — если включён общий режим у
        категории — общие медиа категории (чтобы не дублировать одинаковые
        фото/видео на каждый физический номер одной категории).
        """
        if self.category_id and self.category.use_shared_media:
            return self.category.uploads.all()
        return self.uploads.all()

    def clean(self):
        if bool(self.hotel_id) == bool(self.owner_id):
            raise ValidationError(
                _('Единица должна быть привязана либо к отелю, либо к владельцу (ровно одно из двух)')
            )
        if self.category_id:
            if not self.hotel_id:
                raise ValidationError({'category': _('Категория доступна только для единиц, привязанных к отелю')})
            if self.category.hotel_id != self.hotel_id:
                raise ValidationError({'category': _('Категория должна принадлежать тому же отелю, что и единица')})
        if self.hotel_id:
            populated = [f for f in self.OVERRIDE_FIELDS if getattr(self, f) not in (None, '')]
            if populated:
                raise ValidationError(
                    _('Поля %(fields)s задаются только у самостоятельных единиц (без отеля) — '
                      'для единицы отеля значение всегда берётся у отеля') % {'fields': ", ".join(populated)}
                )
        from core.utils import validate_child_age_settings
        validate_child_age_settings(self.child_price_age_from, self.child_price_age_to)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """При удалении единицы удаляем папку с её медиа"""
        self._delete_media_folder()
        super().delete(*args, **kwargs)

    def _delete_media_folder(self):
        """
        Ускоряющая оптимизация только для локального диска — не источник
        истины: при каскадном удалении каждый Upload и так почистит свой
        файл через pre_delete-сигнал (uploads/signals.py). На нелокальном
        хранилище (S3 и т.п.) пропускаем — там нет "директорий", сигнал
        по каждому файлу отработает сам.
        """
        from django.core.files.storage import default_storage, FileSystemStorage
        if not isinstance(default_storage, FileSystemStorage):
            return
        try:
            folder_path = os.path.join('media', 'users', str(self.user_id), 'units', str(self.id))
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
        except Exception:
            pass


class UnitCategory(models.Model):
    """
    Категория номеров отеля (например, "Стандарт", "Делюкс") — позволяет
    нескольким одинаковым физическим номерам иметь общее описание/цену и,
    опционально, общие фото/видео вместо дублирования на каждый номер.
    """
    hotel = models.ForeignKey(
        'hotels.Hotel', on_delete=models.CASCADE, related_name='categories', verbose_name='Отель'
    )
    name = models.CharField(max_length=255, verbose_name='Название категории')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    use_shared_media = models.BooleanField(
        default=False,
        verbose_name='Общие фото/видео для всех единиц категории',
        help_text='Включено — единицы категории показывают медиа категории вместо своих собственных'
    )
    is_active = models.BooleanField(default=True, verbose_name='Активна')

    # Дети — переопределяет Hotel для юнитов этой категории, если задано
    # (пусто — наследуется дальше, см. bookings.utils.get_effective_child_settings).
    child_price_age_from = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст от (лет)',
        help_text='Пусто — наследовать с отеля. Младше этого возраста — бесплатно. '
                   '0 — бесплатного размещения нет, детская цена с рождения.'
    )
    child_price_age_to = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст до (лет, включительно)'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'unit_categories'
        verbose_name = 'Категория единиц'
        verbose_name_plural = 'Категории единиц'
        ordering = ['hotel', 'name']

    def __str__(self):
        return f"{self.hotel.name} — {self.name}"

    def clean(self):
        from core.utils import validate_child_age_settings
        validate_child_age_settings(self.child_price_age_from, self.child_price_age_to)


class UnitService(models.Model):
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name='unit_services', verbose_name='Единица')
    service = models.ForeignKey(
        'services.Service', on_delete=models.CASCADE, related_name='units', verbose_name='Услуга'
    )
    is_available = models.BooleanField(default=True, verbose_name='Доступна')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'unit_services'
        unique_together = ('unit', 'service')
        verbose_name = 'Услуга единицы'
        verbose_name_plural = 'Услуги единиц'

    def __str__(self):
        return f"{self.unit.name} - {self.service.name}"


class CategoryService(models.Model):
    """
    Услуга, подключённая сразу ко ВСЕМ единицам категории — чтобы не
    подключать одну и ту же услугу отдельно к каждому юниту категории.
    Эффективный список услуг юнита — объединение CategoryService его
    категории (если есть) и его собственных UnitService, см.
    services.utils.get_effective_unit_services(): запись на уровне ЮНИТА
    (в любую сторону — и is_available=True, и is_available=False) всегда
    побеждает запись на уровне категории для той же услуги.
    """
    category = models.ForeignKey(
        UnitCategory, on_delete=models.CASCADE, related_name='category_services', verbose_name='Категория'
    )
    service = models.ForeignKey(
        'services.Service', on_delete=models.CASCADE, related_name='categories', verbose_name='Услуга'
    )
    is_available = models.BooleanField(default=True, verbose_name='Доступна')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'category_services'
        unique_together = ('category', 'service')
        verbose_name = 'Услуга категории'
        verbose_name_plural = 'Услуги категорий'

    def __str__(self):
        return f"{self.category.name} - {self.service.name}"


class ManagerUnitAccess(models.Model):
    """
    Разрешение конкретному менеджеру работать с конкретной единицей — нужно
    для самостоятельных единиц (без отеля, там нет ManagerHotelAccess) и как
    точечное разрешение на отдельные номера внутри отеля, если владелец не
    хочет открывать менеджеру весь отель целиком. Имеет смысл только когда у
    менеджера включён User.restrict_to_assigned_locations (см. accounts/models.py).
    """
    manager = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='unit_access', verbose_name='Менеджер'
    )
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name='manager_access', verbose_name='Единица')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'manager_unit_access'
        verbose_name = 'Доступ менеджера к единице'
        verbose_name_plural = 'Доступы менеджеров к единицам'
        unique_together = ('manager', 'unit')

    def __str__(self):
        return f'{self.manager.username} → {self.unit.name}'

    def clean(self):
        if self.manager_id and self.manager.role != 'manager':
            raise ValidationError({'manager': _('Доступ можно выдать только пользователю с ролью manager')})
        if self.manager_id and self.unit_id and self.manager.account_owner_id != self.unit.user.id:
            raise ValidationError(_('Менеджер должен принадлежать тому же владельцу, что и единица'))

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
