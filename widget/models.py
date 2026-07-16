# widget/models.py

import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from .theme import DEFAULT_WIDGET_THEME, validate_widget_theme

WIDGET_TYPE_CHOICES = [
    ('booking', 'Виджет бронирования'),   # форма поиска по датам + результаты + бронь
    ('catalog', 'Виджет каталога'),        # витрина конкретных юнитов (по scope) сразу с ценами
]


class Widget(models.Model):
    """
    Конфигурация одного встраиваемого виджета — владелец может завести
    несколько (разного назначения/оформления/области действия), каждый со
    своим публичным widget_key. Не называется WidgetConfig — это имя уже
    занято AppConfig-классом в widget/apps.py.
    """
    user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='widgets', verbose_name='Владелец')
    name = models.CharField(max_length=255, verbose_name='Название')
    widget_type = models.CharField(max_length=20, choices=WIDGET_TYPE_CHOICES, default='booking', verbose_name='Тип виджета')
    widget_key = models.CharField(max_length=64, unique=True, editable=False, db_index=True, verbose_name='Публичный ключ виджета')
    is_active = models.BooleanField(default=True, verbose_name='Активен')

    hotels = models.ManyToManyField('hotels.Hotel', blank=True, related_name='widgets', verbose_name='Ограничение по отелям')
    units = models.ManyToManyField('units.Unit', blank=True, related_name='widgets', verbose_name='Ограничение по юнитам')
    categories = models.ManyToManyField('units.UnitCategory', blank=True, related_name='widgets', verbose_name='Ограничение по категориям')

    theme = models.JSONField(default=dict, blank=True, verbose_name='Оформление (переопределения поверх дефолтов)')
    allowed_domains = models.JSONField(
        default=list, blank=True,
        verbose_name='Разрешённые домены встраивания',
        help_text='Пусто — без ограничений. Поддерживает "*.example.com" для поддоменов.'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'widgets'
        verbose_name = 'Виджет'
        verbose_name_plural = 'Виджеты'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.get_widget_type_display()})'

    def clean(self):
        if self.theme:
            validate_widget_theme(self.theme)
        if self.allowed_domains:
            if not isinstance(self.allowed_domains, list) or not all(
                isinstance(d, str) and d.strip() for d in self.allowed_domains
            ):
                raise ValidationError({'allowed_domains': _('Ожидается список непустых строк-доменов')})

    def save(self, *args, **kwargs):
        if not self.widget_key:
            self.widget_key = uuid.uuid4().hex
        super().save(*args, **kwargs)

    def regenerate_key(self):
        self.widget_key = uuid.uuid4().hex
        self.save(update_fields=['widget_key'])
        return self.widget_key

    def get_effective_theme(self):
        return {**DEFAULT_WIDGET_THEME, **(self.theme or {})}

    def get_scoped_hotels_queryset(self):
        from hotels.models import Hotel
        qs = Hotel.objects.filter(user=self.user, is_active=True)
        if self.hotels.exists():
            qs = qs.filter(pk__in=self.hotels.all())
        elif self.units.exists() or self.categories.exists():
            qs = qs.filter(pk__in=self.get_scoped_units_queryset().values_list('hotel_id', flat=True))
        return qs

    def get_scoped_units_queryset(self):
        from django.db.models import Q
        from units.models import Unit
        qs = Unit.objects.filter(Q(hotel__user=self.user) | Q(owner=self.user), is_active=True)
        if self.hotels.exists() or self.units.exists() or self.categories.exists():
            scope_q = Q(pk__in=self.units.all())
            if self.hotels.exists():
                scope_q |= Q(hotel__in=self.hotels.all())
            if self.categories.exists():
                scope_q |= Q(category__in=self.categories.all())
            qs = qs.filter(scope_q)
        return qs
