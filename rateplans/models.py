# rateplans/models.py
"""
Тарифные планы владельца (по образцу bnovo) — намеренно не «Tariff»
(accounts.Tariff — тариф подписки на платформу), чтобы не путать два разных
понятия. Цена больше не задаётся напрямую на Unit: она задаётся в
RatePlanPeriod, привязанном к конкретному (RatePlan, Unit) через
RatePlanUnit — так один и тот же юнит может продаваться сразу по нескольким
тарифам (стандартный/невозвратный/...) с разной ценой и ограничениями.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

ROUNDING_CHOICES = [
    ('none', 'Без округления'),
    ('1', 'До 1'),
    ('10', 'До 10'),
    ('100', 'До 100'),
]

EARLY_LATE_MODE_CHOICES = [
    ('fixed', 'Фиксированная сумма'),
    ('percent', 'Процент от суточной стоимости'),
    ('hourly', 'Почасовая доплата (стоимость суток / 24)'),
]

CANCELLATION_PENALTY_CHOICES = [
    ('percent', 'Процент от стоимости'),
    ('fixed', 'Фиксированная сумма'),
    ('first_night', 'Стоимость первой ночи'),
    ('full', 'Полная стоимость'),
]

GUARANTEE_CHOICES = [
    ('none', 'Без гарантии'),
    ('prepayment', 'Предоплата'),
]

GUARANTEE_PREPAYMENT_TYPE_CHOICES = [
    ('fixed', 'Фиксированная сумма'),
    ('percent', 'Процент'),
]

GUARANTEE_PREPAYMENT_BASE_CHOICES = [
    ('first_night', 'От первой ночи'),
    ('total', 'От всей стоимости бронирования'),
]


def round_price(amount, rounding):
    """
    Округляет цену согласно настройке тарифа (до 1/10/100), затем всегда
    нормализует к 2 знакам после запятой — иначе десятичное умножение/деление
    может оставить больше знаков, чем допускает поле цены в БД.
    """
    if amount is None:
        return amount
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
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
    PRICING_MODE_CHOICES = [
        ('per_unit', 'За сутки на весь номер'),
        ('per_guest', 'За сутки за 1 человека'),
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
                   'конвенция используется и для скидки на ручных бронях (bookings.Booking.price_adjustment_value).'
    )
    price_rounding = models.CharField(
        max_length=4, choices=ROUNDING_CHOICES, default='none', verbose_name='Округление цены'
    )
    pricing_mode = models.CharField(
        max_length=10, choices=PRICING_MODE_CHOICES, default='per_unit', verbose_name='Модель цены',
        help_text='per_unit — RatePlanPeriod.price это цена за сутки на весь номер, состав гостей не '
                   'влияет на стоимость (только на проверку вместимости). per_guest — RatePlanPeriod.price '
                   'это цена за сутки на ОДНОГО взрослого, итог умножается на кол-во взрослых гостей; '
                   'только в этом режиме доступны детские цены (use_child_pricing).'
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

    min_guests = models.PositiveIntegerField(
        default=1, verbose_name='Минимальное количество гостей',
        help_text='Тариф применяется только при guests_count >= min_guests. Значение 1 (по умолчанию) '
                   'означает отсутствие ограничения. Доступно только при pricing_mode=per_guest — цена '
                   'номера целиком (per_unit) не зависит от количества гостей, поэтому такое ограничение '
                   'там не имеет смысла.'
    )
    max_guests = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Максимальное количество гостей',
        help_text='Пусто — без ограничения сверху. Доступно только при pricing_mode=per_guest.'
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

    use_child_pricing = models.BooleanField(
        default=False, verbose_name='Использовать детские цены',
        help_text='Доступно только при pricing_mode=per_guest. Разрешает отмечать гостей брони детьми '
                   '(BookingGuest.child_age) и задавать вторую (детскую) цену на периоды тарифа '
                   '(RatePlanPeriod.child_price)'
    )

    # --- Ранний заезд / поздний выезд ---
    # Опциональная функция тарифа: *_enabled=False означает, что тариф вообще
    # не поддерживает её — тогда включить early_checkin_allowed/late_checkout_allowed
    # на конкретном периоде (RatePlanRestriction) физически нельзя (см. её clean()).
    # Доп. плата считается по calculate_early_checkin_fee/calculate_late_checkout_fee
    # ниже и подключена к созданию брони (bookings.serializers.BookingSerializer).
    early_checkin_enabled = models.BooleanField(
        default=False, verbose_name='Поддерживается ранний заезд'
    )
    early_checkin_mode = models.CharField(
        max_length=10, choices=EARLY_LATE_MODE_CHOICES, default='fixed', verbose_name='Ранний заезд — тип доплаты'
    )
    early_checkin_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name='Ранний заезд — % от суточной стоимости',
        help_text='Используется при early_checkin_mode=percent'
    )
    early_checkin_fixed_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Ранний заезд — фиксированная сумма',
        help_text='Используется при early_checkin_mode=fixed'
    )
    late_checkout_enabled = models.BooleanField(
        default=False, verbose_name='Поддерживается поздний выезд'
    )
    late_checkout_mode = models.CharField(
        max_length=10, choices=EARLY_LATE_MODE_CHOICES, default='fixed', verbose_name='Поздний выезд — тип доплаты'
    )
    late_checkout_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name='Поздний выезд — % от суточной стоимости',
        help_text='Используется при late_checkout_mode=percent'
    )
    late_checkout_fixed_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Поздний выезд — фиксированная сумма',
        help_text='Используется при late_checkout_mode=fixed'
    )

    # --- Правила аннуляции ---
    free_cancellation_days_before = models.PositiveIntegerField(
        default=0, verbose_name='Отмена без штрафа за N дней до заезда',
        help_text='0 — отмена без штрафа недоступна. Может переопределяться на конкретные даты '
                   'через RatePlanCancellationPeriod (например, по 27.11.2025 №1912 п.16).'
    )
    cancellation_penalty_type = models.CharField(
        max_length=15, choices=CANCELLATION_PENALTY_CHOICES, default='full', verbose_name='Тип штрафа за отмену'
    )
    cancellation_penalty_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name='Штраф — % от стоимости',
        help_text='Используется при cancellation_penalty_type=percent'
    )
    cancellation_penalty_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Штраф — фиксированная сумма',
        help_text='Используется при cancellation_penalty_type=fixed'
    )
    cancellation_comment = models.TextField(
        blank=True, default='', verbose_name='Комментарий к правилам аннуляции'
    )

    # --- Гарантия бронирования ---
    # Больше НЕ управляет оплатой через наш платёжный интерфейс (виджет) —
    # там гость всегда платит только сервисный сбор платформы, см.
    # payments.services.get_booking_service_fee_amount. Используется только
    # как удобная предустановка суммы при РУЧНОЙ фиксации оплаты владельцем
    # (BookingSerializer.payment_type='deposit', payments.services.
    # record_manual_booking_payment) — стоимость проживания эта настройка
    # никак не гейтит для широких платежей через сервис, только помогает
    # владельцу быстро посчитать "сколько гость должен был внести предоплаты".
    guarantee_type = models.CharField(
        max_length=10, choices=GUARANTEE_CHOICES, default='none', verbose_name='Гарантия бронирования'
    )
    guarantee_prepayment_type = models.CharField(
        max_length=10, choices=GUARANTEE_PREPAYMENT_TYPE_CHOICES, default='percent',
        verbose_name='Предоплата — тип суммы',
        help_text='Используется при guarantee_type=prepayment'
    )
    guarantee_prepayment_percent_base = models.CharField(
        max_length=15, choices=GUARANTEE_PREPAYMENT_BASE_CHOICES, default='total',
        verbose_name='Предоплата (%) — база расчёта',
        help_text='Используется при guarantee_prepayment_type=percent'
    )
    guarantee_prepayment_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, verbose_name='Предоплата (%)',
        help_text='Используется при guarantee_prepayment_type=percent'
    )
    guarantee_prepayment_fixed_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Предоплата — фиксированная сумма',
        help_text='Используется при guarantee_prepayment_type=fixed'
    )

    # --- Релиз-период ---
    # 0/0 по обеим сторонам — ограничения нет (открыт сразу, закрывается
    # только в момент заезда). Ненулевые значения задают окно продаж
    # относительно даты заезда (00:00 этой даты).
    release_open_days_before = models.PositiveIntegerField(
        default=0, verbose_name='Открыть продажу за N дней до заезда'
    )
    release_open_hours_before = models.PositiveIntegerField(
        default=0, verbose_name='Открыть продажу за N часов до заезда'
    )
    release_close_days_before = models.PositiveIntegerField(
        default=0, verbose_name='Закрыть продажу за N дней до заезда'
    )
    release_close_hours_before = models.PositiveIntegerField(
        default=0, verbose_name='Закрыть продажу за N часов до заезда'
    )

    # --- Доступ менеджеров ---
    restrict_to_managers = models.BooleanField(
        default=False, verbose_name='Ограничить доступ менеджеров',
        help_text='Если включено — тариф доступен при ручном создании брони только менеджерам '
                   'из allowed_managers. По умолчанию (выключено) — доступен всем менеджерам владельца.'
    )
    allowed_managers = models.ManyToManyField(
        'accounts.User', blank=True, related_name='allowed_rate_plans', verbose_name='Разрешённые менеджеры',
        limit_choices_to={'role': 'manager'},
        help_text='Используется только при restrict_to_managers=True'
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
        if self.use_child_pricing and self.pricing_mode != 'per_guest':
            raise ValidationError(
                {'use_child_pricing': _('Детские цены доступны только при pricing_mode=per_guest')}
            )
        if self.max_guests is not None and self.min_guests > self.max_guests:
            raise ValidationError({'max_guests': _('max_guests не может быть меньше min_guests')})
        has_guests_restriction = self.min_guests > 1 or self.max_guests is not None
        if has_guests_restriction and self.pricing_mode != 'per_guest':
            raise ValidationError({
                'min_guests': _('Ограничение по количеству гостей доступно только при pricing_mode=per_guest')
            })

    def _check_no_cycle(self, field_name):
        source_id_attr = f'{field_name}_id'
        source_id = getattr(self, source_id_attr)
        if not source_id:
            return
        if source_id == self.id:
            raise ValidationError({field_name: _('Тариф не может ссылаться сам на себя')})
        seen = {self.id} if self.id else set()
        node = getattr(self, field_name)
        while node is not None:
            if node.id in seen:
                raise ValidationError({field_name: _('Обнаружен цикл в цепочке тарифов-источников')})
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

    def accepts_guests_count(self, guests_count):
        """True, если тариф применим при данном общем количестве гостей (взрослые + дети)."""
        if guests_count < self.min_guests:
            return False
        if self.max_guests is not None and guests_count > self.max_guests:
            return False
        return True

    def get_free_cancellation_days_before(self, check_in):
        """
        Кол-во дней до заезда, за которое отмена ещё без штрафа — с учётом
        возможного переопределения на конкретные даты (RatePlanCancellationPeriod).
        """
        override = self.cancellation_periods.filter(
            start_date__lte=check_in, end_date__gte=check_in
        ).first()
        return override.free_cancellation_days_before if override else self.free_cancellation_days_before

    def is_within_release_window(self, check_in):
        """
        True, если на текущий момент тариф открыт для продажи для заезда
        check_in. release_*_days/hours_before=0 по обеим полям одной стороны
        означает "ограничения с этой стороны нет".
        """
        now = timezone.now()
        check_in_dt = timezone.make_aware(datetime.combine(check_in, time.min))

        if self.release_open_days_before or self.release_open_hours_before:
            open_threshold = check_in_dt - timedelta(
                days=self.release_open_days_before, hours=self.release_open_hours_before
            )
            if now < open_threshold:
                return False

        if self.release_close_days_before or self.release_close_hours_before:
            close_threshold = check_in_dt - timedelta(
                days=self.release_close_days_before, hours=self.release_close_hours_before
            )
            if now > close_threshold:
                return False

        return True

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
            start_date__lte=date, end_date__gte=date, is_active=True,
        ).first()
        return period.price if period else None

    def _resolve_price_source_chain(self):
        """
        Цепочка [self, ..., терминальный тариф] по derived_from — цена
        фактически всегда берётся из RatePlanPeriod терминального звена (то,
        у которого price_mode != 'derived' либо derived_from не задан), а
        каждое промежуточное звено (включая self) применяет свою процентную
        корректировку (price_adjustment_percent/price_rounding) поверх —
        см. get_price_for_unit_date(). Цикл невозможен (проверяется в
        clean()/_check_no_cycle), seen — подстраховка на случай гонки данных.
        """
        chain = [self]
        seen = {self.id}
        node = self
        while node.price_mode == 'derived' and node.derived_from_id and node.derived_from_id not in seen:
            node = node.derived_from
            seen.add(node.id)
            chain.append(node)
        return chain

    def get_calendar_bulk(self, units, start_date, end_date):
        """
        Календарь тарифа сразу для НЕСКОЛЬКИХ единиц за диапазон
        [start_date, end_date] (обе даты включительно) — как раньше
        get_calendar(unit, ...), но батчит все запросы (RatePlanPeriod,
        RatePlanRestriction, Booking — через bookings.utils.get_occupancy_by_unit)
        по unit_id__in один раз на весь вызов, а не по одному запросу на
        юнит. Для derived-тарифов периоды терминального тарифа-источника
        цепочки тоже предзагружаются одним батч-запросом (а не рекурсивным
        SQL-запросом на каждый день на каждый юнит, как было раньше).

        Юниты, не подключённые к тарифу (нет RatePlanUnit) — тоже попадают в
        ответ: price=None, ограничения по умолчанию, occupied=None (бронь
        для юнита вне тарифа не считаем — это не про сам тариф).

        Возвращает {unit_id: {date_iso: {...}}}, где день:
        {price, child_price, currency, period_id, sales_closed, checkin_closed,
        early_checkin_allowed, late_checkout_allowed, restriction_id, occupied}.
        currency — accounts.User.currency владельца тарифа (self.owner.currency),
        одна и та же для всех дней/юнитов ответа (валюта account-wide, не
        переопределяется по юниту/дню) — продублирована в каждом дне, а не
        вынесена одним полем на весь ответ, чтобы не менять форму {unit_id: {день}}.
        period_id — id RatePlanPeriod, только для тарифов с price_mode='manual'
        (у derived нет своего периода — цена не редактируется на этом тарифе
        напрямую). child_price — по той же причине и тем же правилам, что и
        period_id, только для price_mode='manual': детская цена не
        каскадируется по цепочке derived_from (см.
        bookings.utils.get_child_nightly_price — для derived-тарифов она
        всегда None, ребёнок считается по цене взрослого). occupied — None
        либо словарь из bookings.utils.get_occupancy_by_unit (booking_id,
        guest_name, check_in, check_out, status, total_price, paid_amount,
        service_fee_paid_amount, amount_due, currency, guests_need_reconciliation,
        requested_early_checkin, requested_late_checkout).
        """
        from bookings.utils import get_occupancy_by_unit

        units = list(units)
        unit_ids = [u.id for u in units]

        attached_unit_ids = set(
            RatePlanUnit.objects.filter(rate_plan=self, unit_id__in=unit_ids).values_list('unit_id', flat=True)
        )

        chain = self._resolve_price_source_chain()
        terminal = chain[-1]
        adjustment_chain = list(reversed(chain[:-1]))  # от терминального к self, для применения % по цепочке

        periods_by_unit = {}
        for period in RatePlanPeriod.objects.filter(
            rate_plan_unit__rate_plan=terminal, rate_plan_unit__unit_id__in=attached_unit_ids,
            start_date__lte=end_date, end_date__gte=start_date, is_active=True,
        ).select_related('rate_plan_unit'):
            periods_by_unit.setdefault(period.rate_plan_unit.unit_id, []).append(period)

        restrictions_by_unit = {}
        for restriction in RatePlanRestriction.objects.filter(
            rate_plan_unit__rate_plan=self, rate_plan_unit__unit_id__in=attached_unit_ids,
            start_date__lte=end_date, end_date__gte=start_date, is_active=True,
        ).select_related('rate_plan_unit'):
            restrictions_by_unit.setdefault(restriction.rate_plan_unit.unit_id, []).append(restriction)

        occupancy_by_unit = get_occupancy_by_unit(attached_unit_ids, start_date, end_date)

        all_dates = []
        current = start_date
        while current <= end_date:
            all_dates.append(current)
            current += timedelta(days=1)

        currency = self.owner.currency
        empty_day = {
            'price': None, 'child_price': None, 'currency': currency, 'period_id': None,
            'sales_closed': False, 'checkin_closed': False,
            'early_checkin_allowed': False, 'late_checkout_allowed': False,
            'restriction_id': None, 'occupied': None,
        }

        result = {}
        for unit in units:
            unit_result = {}
            if unit.id not in attached_unit_ids:
                for day in all_dates:
                    unit_result[day.isoformat()] = dict(empty_day)
                result[unit.id] = unit_result
                continue

            unit_periods = periods_by_unit.get(unit.id, [])
            unit_restrictions = restrictions_by_unit.get(unit.id, [])
            unit_occupancy = occupancy_by_unit.get(unit.id, {})

            for day in all_dates:
                period_row = next((p for p in unit_periods if p.start_date <= day <= p.end_date), None)
                price = period_row.price if period_row else None
                for adj_node in adjustment_chain:
                    if price is None:
                        break
                    price = round_price(price * (1 - adj_node.price_adjustment_percent / 100), adj_node.price_rounding)
                period_id = period_row.id if (period_row and self.price_mode == 'manual') else None
                child_price = period_row.child_price if (period_row and self.price_mode == 'manual') else None

                restriction_row = next((r for r in unit_restrictions if r.start_date <= day <= r.end_date), None)
                date_iso = day.isoformat()
                unit_result[date_iso] = {
                    'price': price,
                    'child_price': child_price,
                    'currency': currency,
                    'period_id': period_id,
                    'sales_closed': restriction_row.sales_closed if restriction_row else False,
                    'checkin_closed': restriction_row.checkin_closed if restriction_row else False,
                    'early_checkin_allowed': restriction_row.early_checkin_allowed if restriction_row else False,
                    'late_checkout_allowed': restriction_row.late_checkout_allowed if restriction_row else False,
                    'restriction_id': restriction_row.id if restriction_row else None,
                    'occupied': unit_occupancy.get(date_iso),
                }
            result[unit.id] = unit_result
        return result

    def calculate_early_checkin_fee(self, unit, check_in, hours=None):
        """
        Доплата за ранний заезд. Базовая суточная цена берётся за ночь
        check_in (первую ночь брони). При early_checkin_mode=fixed
        используется early_checkin_fixed_amount тарифа — доп. ввод не нужен.
        """
        return self._calculate_early_late_fee(
            self.early_checkin_mode, self.early_checkin_percent, self.early_checkin_fixed_amount,
            unit, check_in, hours,
        )

    def calculate_late_checkout_fee(self, unit, check_out, hours=None):
        """
        Доплата за поздний выезд. Базовая суточная цена берётся за
        последнюю ночь брони (check_out - 1 день).
        """
        last_night = check_out - timedelta(days=1)
        return self._calculate_early_late_fee(
            self.late_checkout_mode, self.late_checkout_percent, self.late_checkout_fixed_amount,
            unit, last_night, hours,
        )

    def _calculate_early_late_fee(self, mode, percent, fixed_amount, unit, reference_date, hours):
        if mode == 'fixed':
            return round_price(fixed_amount, self.price_rounding)

        daily_rate = self.get_price_for_unit_date(unit, reference_date) or Decimal('0')
        if mode == 'percent':
            return round_price(daily_rate * (percent / 100), self.price_rounding)
        if mode == 'hourly':
            return round_price((daily_rate / 24) * (hours or 0), self.price_rounding)
        return Decimal('0')

    def calculate_guarantee_amount(self, unit, check_in, total_price):
        """
        Сумма, которую нужно оплатить сейчас, чтобы гарантировать бронь
        (guarantee_type=prepayment) — 0, если гарантия не настроена.
        Капается по total_price, чтобы фикс.сумма/процент никогда не
        превышали саму стоимость брони.
        """
        if self.guarantee_type != 'prepayment':
            return Decimal('0')
        if self.guarantee_prepayment_type == 'fixed':
            amount = self.guarantee_prepayment_fixed_amount
        else:
            base = total_price
            if self.guarantee_prepayment_percent_base == 'first_night':
                base = self.get_price_for_unit_date(unit, check_in) or Decimal('0')
            amount = base * (self.guarantee_prepayment_percent / 100)
        return round_price(min(amount, total_price), self.price_rounding)


class RatePlanCancellationPeriod(models.Model):
    """
    Переопределение free_cancellation_days_before на конкретные даты заезда
    (например, по 27.11.2025 №1912 п.16 — более строгие правила на отдельные
    периоды, чем базовое правило тарифа).
    """
    rate_plan = models.ForeignKey(
        RatePlan, on_delete=models.CASCADE, related_name='cancellation_periods', verbose_name='Тариф'
    )
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    free_cancellation_days_before = models.PositiveIntegerField(
        verbose_name='Отмена без штрафа за N дней до заезда (на этот период)'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'rate_plan_cancellation_periods'
        verbose_name = 'Период правил аннуляции'
        verbose_name_plural = 'Периоды правил аннуляции'
        ordering = ['start_date']

    def __str__(self):
        return f'{self.rate_plan.name}: {self.start_date} - {self.end_date} ({self.free_cancellation_days_before} дн.)'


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
            raise ValidationError(_('Единица должна принадлежать тому же владельцу, что и тариф'))

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class RatePlanPeriod(models.Model):
    """Цена тарифа для единицы на период — заменяет units.UnitPrice.

    Флаги доступности (запрет брони/заезда, ранний заезд/поздний выезд)
    вынесены в отдельную сущность RatePlanRestriction — цена и ограничения
    задаются независимыми диапазонами дат, чтобы можно было точечно
    закрыть один день без разрезания ценового периода вручную.
    """
    rate_plan_unit = models.ForeignKey(
        RatePlanUnit, on_delete=models.CASCADE, related_name='periods', verbose_name='Подключение тариф-единица'
    )
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Цена за ночь',
        help_text='Обязательна, если у тарифа price_mode=manual; игнорируется при price_mode=derived'
    )
    child_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Цена за ночь для ребёнка',
        help_text='Используется только если у тарифа use_child_pricing=True; не задана — детский гость '
                   'в диапазоне скидки считается по обычной цене этого периода'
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
            if price_mode == 'manual' and self.price is None:
                raise ValidationError({'price': _('Цена обязательна для тарифа с price_mode=manual')})
            overlapping = RatePlanPeriod.objects.filter(
                rate_plan_unit_id=self.rate_plan_unit_id,
                start_date__lte=self.end_date, end_date__gte=self.start_date,
            ).exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    _('Период пересекается с уже существующим для этой единицы — '
                      'используйте set_price_period() для редактирования пересекающихся диапазонов')
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        ensure_default_restrictions(self.rate_plan_unit, self.start_date, self.end_date)


class RatePlanRestriction(models.Model):
    """
    Флаги доступности тарифа для единицы на период — параллельно и
    независимо от цены (RatePlanPeriod). Диапазон может не совпадать с
    ценовыми периодами и может существовать даже там, где цены ещё нет
    (тогда бронирование всё равно невозможно из-за отсутствия цены).

    Не создавайте/редактируйте строки напрямую через .objects.create() —
    используйте set_restriction()/ensure_default_restrictions() ниже,
    чтобы диапазоны одного rate_plan_unit никогда не пересекались (иначе
    закрывающая строка может быть "перекрыта" более широкой открытой).
    """
    rate_plan_unit = models.ForeignKey(
        RatePlanUnit, on_delete=models.CASCADE, related_name='restrictions', verbose_name='Подключение тариф-единица'
    )
    start_date = models.DateField(verbose_name='Дата начала')
    end_date = models.DateField(verbose_name='Дата окончания')
    sales_closed = models.BooleanField(
        default=False, verbose_name='Запрет на бронирование',
        help_text='Единица недоступна по этому тарифу на весь период — как если бы цены не было вовсе'
    )
    checkin_closed = models.BooleanField(
        default=False, verbose_name='Закрыть на заезд',
        help_text='Новые брони с датой заезда внутри периода запрещены; уже идущее проживание, '
                   'начатое раньше, не затрагивается'
    )
    early_checkin_allowed = models.BooleanField(
        default=False, verbose_name='Разрешён ранний заезд',
        help_text='Можно включить только если у тарифа early_checkin_enabled=True. Даже если '
                   'разрешён — фактически недоступен, если в этот же день выезжает другой гость'
    )
    late_checkout_allowed = models.BooleanField(
        default=False, verbose_name='Разрешён поздний выезд',
        help_text='Можно включить только если у тарифа late_checkout_enabled=True. Даже если '
                   'разрешён — фактически недоступен, если в этот же день заезжает другой гость'
    )
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'rate_plan_restrictions'
        verbose_name = 'Ограничение тарифа'
        verbose_name_plural = 'Ограничения тарифа'
        ordering = ['start_date']
        constraints = [
            models.UniqueConstraint(
                fields=['rate_plan_unit', 'start_date', 'end_date'], name='unique_rate_plan_restriction'
            )
        ]

    def __str__(self):
        return f'{self.rate_plan_unit}: {self.start_date} - {self.end_date}'

    def clean(self):
        if self.rate_plan_unit_id:
            rate_plan = self.rate_plan_unit.rate_plan
            if self.early_checkin_allowed and not rate_plan.early_checkin_enabled:
                raise ValidationError({
                    'early_checkin_allowed': _('Тариф не поддерживает ранний заезд (early_checkin_enabled=False)')
                })
            if self.late_checkout_allowed and not rate_plan.late_checkout_enabled:
                raise ValidationError({
                    'late_checkout_allowed': _('Тариф не поддерживает поздний выезд (late_checkout_enabled=False)')
                })
            overlapping = RatePlanRestriction.objects.filter(
                rate_plan_unit_id=self.rate_plan_unit_id,
                start_date__lte=self.end_date, end_date__gte=self.start_date,
            ).exclude(pk=self.pk)
            if overlapping.exists():
                raise ValidationError(
                    _('Период пересекается с уже существующим для этой единицы — '
                      'используйте set_restriction() для редактирования пересекающихся диапазонов')
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


def _default_restriction_flags(rate_plan):
    return dict(
        sales_closed=False, checkin_closed=False,
        early_checkin_allowed=rate_plan.early_checkin_enabled,
        late_checkout_allowed=rate_plan.late_checkout_enabled,
    )


def ensure_default_restrictions(rate_plan_unit, start_date, end_date):
    """
    Заполняет дефолтными флагами только те даты внутри [start_date, end_date],
    где ещё нет вообще никакой строки RatePlanRestriction — вызывается
    автоматически при сохранении RatePlanPeriod (создании/изменении цены).
    Не трогает уже существующие (в т.ч. вручную закрытые) даты.
    """
    from django.db import transaction

    rate_plan = rate_plan_unit.rate_plan
    with transaction.atomic():
        covering = RatePlanRestriction.objects.select_for_update().filter(
            rate_plan_unit=rate_plan_unit, start_date__lte=end_date, end_date__gte=start_date,
        ).order_by('start_date')

        cursor = start_date
        gaps = []
        for row in covering:
            if row.start_date > cursor:
                gaps.append((cursor, row.start_date - timedelta(days=1)))
            cursor = max(cursor, row.end_date + timedelta(days=1))
            if cursor > end_date:
                break
        if cursor <= end_date:
            gaps.append((cursor, end_date))

        flags = _default_restriction_flags(rate_plan)
        for gap_start, gap_end in gaps:
            RatePlanRestriction.objects.create(
                rate_plan_unit=rate_plan_unit, start_date=gap_start, end_date=gap_end, **flags,
            )


def set_price_period(rate_plan_unit, start_date, end_date, price=None, child_price=None):
    """
    Явное редактирование цены на диапазон (в т.ч. на 1 день). Тот же принцип,
    что и у set_restriction ниже — обрезает/разбивает/удаляет пересекающиеся
    существующие RatePlanPeriod так, чтобы диапазоны не пересекались, затем
    создаёт новую строку для ровно [start_date, end_date] с переданной ценой.
    Каждое затронутое сохранение идёт через обычный RatePlanPeriod.save(),
    поэтому ensure_default_restrictions() срабатывает как обычно.

    price=None — это "очистить цену на диапазон" (используется, например,
    удалением цен в шахматке). Для price_mode=manual период с price=None
    невалиден — RatePlanPeriod.clean() требует цену обязательной — поэтому
    очистка не создаёт null-период, а просто освобождает диапазон:
    пересекающиеся периоды всё равно обрезаются/удаляются как обычно, но
    новая строка на [start_date, end_date] не создаётся вовсе (тот же
    эффект для календаря/бронирования, что и null-период — "цены нет").
    В этом случае возвращает None вместо созданного периода.
    """
    from django.db import transaction

    with transaction.atomic():
        overlapping = RatePlanPeriod.objects.select_for_update().filter(
            rate_plan_unit=rate_plan_unit, start_date__lte=end_date, end_date__gte=start_date,
        )
        for row in overlapping:
            starts_before = row.start_date < start_date
            ends_after = row.end_date > end_date
            if starts_before and ends_after:
                # Новый диапазон целиком внутри строки — режем на левый и
                # правый остаток, сохраняя исходную цену (и детскую) на обеих частях.
                right_end = row.end_date
                row.end_date = start_date - timedelta(days=1)
                row.save()
                RatePlanPeriod.objects.create(
                    rate_plan_unit=rate_plan_unit,
                    start_date=end_date + timedelta(days=1), end_date=right_end,
                    price=row.price, child_price=row.child_price, is_active=row.is_active,
                )
            elif starts_before and not ends_after:
                row.end_date = start_date - timedelta(days=1)
                row.save()
            elif ends_after and not starts_before:
                row.start_date = end_date + timedelta(days=1)
                row.save()
            else:
                row.delete()

        if price is None:
            return None

        return RatePlanPeriod.objects.create(
            rate_plan_unit=rate_plan_unit, start_date=start_date, end_date=end_date,
            price=price, child_price=child_price,
        )


def set_restriction(rate_plan_unit, start_date, end_date, sales_closed=False, checkin_closed=False,
                     early_checkin_allowed=False, late_checkout_allowed=False):
    """
    Явное редактирование флагов на диапазон (в т.ч. на 1 день). Обрезает/
    разбивает/удаляет пересекающиеся существующие строки так, чтобы после
    операции диапазоны снова не пересекались, затем создаёт новую строку
    для ровно [start_date, end_date] с переданными флагами.
    """
    from django.db import transaction

    rate_plan = rate_plan_unit.rate_plan
    if early_checkin_allowed and not rate_plan.early_checkin_enabled:
        raise ValidationError({
            'early_checkin_allowed': _('Тариф не поддерживает ранний заезд (early_checkin_enabled=False)')
        })
    if late_checkout_allowed and not rate_plan.late_checkout_enabled:
        raise ValidationError({
            'late_checkout_allowed': _('Тариф не поддерживает поздний выезд (late_checkout_enabled=False)')
        })

    with transaction.atomic():
        overlapping = RatePlanRestriction.objects.select_for_update().filter(
            rate_plan_unit=rate_plan_unit, start_date__lte=end_date, end_date__gte=start_date,
        )
        for row in overlapping:
            starts_before = row.start_date < start_date
            ends_after = row.end_date > end_date
            if starts_before and ends_after:
                # Новый диапазон целиком внутри строки — режем на левый и
                # правый остаток, сохраняя исходные флаги на обеих частях.
                right_end = row.end_date
                row.end_date = start_date - timedelta(days=1)
                row.save()
                RatePlanRestriction.objects.create(
                    rate_plan_unit=rate_plan_unit,
                    start_date=end_date + timedelta(days=1), end_date=right_end,
                    sales_closed=row.sales_closed, checkin_closed=row.checkin_closed,
                    early_checkin_allowed=row.early_checkin_allowed,
                    late_checkout_allowed=row.late_checkout_allowed,
                    is_active=row.is_active,
                )
            elif starts_before and not ends_after:
                row.end_date = start_date - timedelta(days=1)
                row.save()
            elif ends_after and not starts_before:
                row.start_date = end_date + timedelta(days=1)
                row.save()
            else:
                row.delete()

        return RatePlanRestriction.objects.create(
            rate_plan_unit=rate_plan_unit, start_date=start_date, end_date=end_date,
            sales_closed=sales_closed, checkin_closed=checkin_closed,
            early_checkin_allowed=early_checkin_allowed, late_checkout_allowed=late_checkout_allowed,
        )
