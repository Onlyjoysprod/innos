# rateplans/models.py
"""
Тарифные планы владельца (по образцу bnovo) — намеренно не «Tariff»
(accounts.Tariff — тариф подписки на платформу), чтобы не путать два разных
понятия. Цена больше не задаётся напрямую на Unit: она задаётся в
RatePlanPeriod, привязанном к конкретному (RatePlan, Unit) через
RatePlanUnit — так один и тот же юнит может продаваться сразу по нескольким
тарифам (стандартный/невозвратный/...) с разной ценой и ограничениями.
"""

from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import models

ROUNDING_CHOICES = [
    ('none', 'Без округления'),
    ('1', 'До 1'),
    ('10', 'До 10'),
    ('100', 'До 100'),
]


def round_price(amount, rounding):
    """
    Округляет цену согласно настройке тарифа (до 1/10/100), затем всегда
    нормализует к 2 знакам после запятой — иначе десятичное умножение/деление
    может оставить больше знаков, чем допускает поле цены в БД.
    """
    if amount is None:
        return amount
    if rounding != 'none':
        step = Decimal(rounding)
        amount = (amount / step).to_integral_value(rounding=ROUND_HALF_UP) * step
    return amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class RatePlan(models.Model):
    PRICE_MODE_CHOICES = [
        ('manual', 'Указывается вручную'),
        ('derived', 'Рассчитывается на основе другого тарифа'),
    ]
    MIN_NIGHTS_MODE_CHOICES = [
        ('manual', 'Указывается вручную'),
        ('inherited', 'Наследуется от другого тарифа'),
    ]

    owner = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='rate_plans', verbose_name='Владелец'
    )
    name = models.CharField(max_length=255, verbose_name='Название')

    price_mode = models.CharField(
        max_length=10, choices=PRICE_MODE_CHOICES, default='manual', verbose_name='Источник цены'
    )
    derived_from = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='derived_plans',
        verbose_name='Тариф-источник цены',
        help_text='Используется, если price_mode=derived'
    )
    price_adjustment_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        verbose_name='Скидка/наценка (%)',
        help_text='Положительное значение — скидка (уменьшает цену), отрицательное — наценка. '
                   'Применяется к цене тарифа-источника при price_mode=derived. Та же знаковая '
                   'конвенция используется и для скидки на ручных бронях (bookings.Booking.discount_percent).'
    )
    price_rounding = models.CharField(
        max_length=4, choices=ROUNDING_CHOICES, default='none', verbose_name='Округление цены'
    )

    min_nights_mode = models.CharField(
        max_length=10, choices=MIN_NIGHTS_MODE_CHOICES, default='manual',
        verbose_name='Источник мин. количества ночей'
    )
    min_nights = models.PositiveIntegerField(default=1, verbose_name='Минимальное количество ночей')
    min_nights_source = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='min_nights_dependents',
        verbose_name='Тариф-источник мин. количества ночей',
        help_text='Используется, если min_nights_mode=inherited'
    )

    included_services = models.ManyToManyField(
        'services.Service', blank=True, related_name='rate_plans', verbose_name='Включённые услуги'
    )

    available_front_desk = models.BooleanField(
        default=True, verbose_name='Доступен для бронирования «от стойки»'
    )
    available_booking_engine = models.BooleanField(
        default=False, verbose_name='Доступен в модуле бронирования (виджет)'
    )
    available_ota = models.BooleanField(
        default=False, verbose_name='Доступен в каналах продаж (OTA)'
    )

    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rate_plans'
        verbose_name = 'Тарифный план'
        verbose_name_plural = 'Тарифные планы'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.owner.username})'

    def clean(self):
        self._check_no_cycle('derived_from')
        self._check_no_cycle('min_nights_source')

    def _check_no_cycle(self, field_name):
        source_id_attr = f'{field_name}_id'
        source_id = getattr(self, source_id_attr)
        if not source_id:
            return
        if source_id == self.id:
            raise ValidationError({field_name: 'Тариф не может ссылаться сам на себя'})
        seen = {self.id} if self.id else set()
        node = getattr(self, field_name)
        while node is not None:
            if node.id in seen:
                raise ValidationError({field_name: 'Обнаружен цикл в цепочке тарифов-источников'})
            seen.add(node.id)
            node = getattr(node, field_name)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def get_effective_min_nights(self):
        node = self
        seen = set()
        while node.min_nights_mode == 'inherited' and node.min_nights_source_id and node.id not in seen:
            seen.add(node.id)
            node = node.min_nights_source
        return node.min_nights

    def get_price_for_unit_date(self, unit, date):
        """Цена тарифа для единицы на конкретную дату, либо None — не продаётся."""
        if self.price_mode == 'derived' and self.derived_from_id:
            base = self.derived_from.get_price_for_unit_date(unit, date)
            if base is None:
                return None
            adjusted = base * (1 - self.price_adjustment_percent / 100)
            return round_price(adjusted, self.price_rounding)

        period = RatePlanPeriod.objects.filter(
            rate_plan_unit__rate_plan=self, rate_plan_unit__unit=unit,
            start_date__lte=date, end_date__gte=date, is_active=True, sales_closed=False,
        ).first()
        return period.price if period else None


class RatePlanUnit(models.Model):
    """Подключение тарифа к конкретной бронируемой единице."""
    rate_plan = models.ForeignKey(
        RatePlan, on_delete=models.CASCADE, related_name='rate_plan_units', verbose_name='Тариф'
    )
    unit = models.ForeignKey(
        'units.Unit', on_delete=models.CASCADE, related_name='rate_plan_units', verbose_name='Единица'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'rate_plan_units'
        verbose_name = 'Подключение тарифа к единице'
        verbose_name_plural = 'Подключения тарифов к единицам'
        unique_together = ('rate_plan', 'unit')

    def __str__(self):
        return f'{self.rate_plan.name} — {self.unit.name}'

    def clean(self):
        if self.unit_id and self.rate_plan_id and self.unit.user != self.rate_plan.owner:
            raise ValidationError('Единица должна принадлежать тому же владельцу, что и тариф')

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class RatePlanPeriod(models.Model):
    """Цена (и флаги доступности) тарифа для единицы на период — заменяет units.UnitPrice."""
    rate_plan_unit = models.ForeignKey(
        RatePlanUnit, on_delete=models.CASCADE, related_name='periods', verbose_name='Подключение тариф-единица'
    )
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Цена за ночь',
        help_text='Обязательна, если у тарифа price_mode=manual (и период не закрыт для продаж); '
                   'игнорируется при price_mode=derived'
    )
    sales_closed = models.BooleanField(
        default=False, verbose_name='Закрыть продажи',
        help_text='Единица недоступна по этому тарифу на весь период — как если бы цены не было вовсе'
    )
    checkin_closed = models.BooleanField(
        default=False, verbose_name='Закрыть на заезд',
        help_text='Новые брони с датой заезда внутри периода запрещены; уже идущее проживание, '
                   'начатое раньше, не затрагивается'
    )
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rate_plan_periods'
        verbose_name = 'Период тарифа'
        verbose_name_plural = 'Периоды тарифа'
        ordering = ['start_date']
        constraints = [
            models.UniqueConstraint(
                fields=['rate_plan_unit', 'start_date', 'end_date'], name='unique_rate_plan_period'
            )
        ]

    def __str__(self):
        return f'{self.rate_plan_unit}: {self.price} ({self.start_date} - {self.end_date})'

    def clean(self):
        if self.rate_plan_unit_id:
            price_mode = self.rate_plan_unit.rate_plan.price_mode
            if price_mode == 'manual' and self.price is None and not self.sales_closed:
                raise ValidationError({'price': 'Цена обязательна для тарифа с price_mode=manual'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
