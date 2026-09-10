# dashboard/serializers.py

from rest_framework import serializers
from bookings.serializers import BookingSerializer


class SubscriptionStatusSerializer(serializers.Serializer):
    tariff = serializers.CharField(allow_null=True)
    is_active = serializers.BooleanField()
    expires_at = serializers.DateTimeField(allow_null=True)
    days_remaining = serializers.IntegerField(allow_null=True)
    auto_renew = serializers.BooleanField()


class ServiceFeeDebtMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    bonus_eligible = serializers.BooleanField(
        help_text='Совокупный сервисный сбор месяца (оплаченный гостями + начисленный в долг) достиг '
                   'TariffPlan.monthly_service_fee_bonus_threshold — при погашении долга за этот месяц '
                   'будет применена бонус-скидка (если ещё не выдавалась).'
    )


class DebtSerializer(serializers.Serializer):
    """
    Долг — отдельный от balance учёт (см. payments.models.TariffDebt/
    ServiceFeeDebt). outstanding_total — та же сумма, что используется для
    блокировки доступа (is_blocked, TariffPlan.negative_balance_limit).

    gross_*/settled_* следуют той же логике total/this_month, что и revenue
    выше — gross считается по accrued_at (когда долг НАЧИСЛЕН), settled — по
    DebtSettlement.created_at (когда долг ПОГАШЕН), это разные моменты
    времени (долг, начисленный в одном месяце, может быть погашен в другом).
    outstanding_total (остаток к погашению) НЕ зависит от month — как и
    revenue.amount_due_total, это всегда «живое» текущее состояние.
    """
    gross_total = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='Начислено всего (тариф + сервисный сбор), без сторно.'
    )
    gross_this_month = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Начислено за календарный месяц из ?month=YYYY-MM (или текущий, если не передан) — по accrued_at.'
    )
    settled_total = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Погашено всего (оплата + отмечено суперпользователем + списано без оплаты — все три способа).'
    )
    settled_this_month = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Погашено за календарный месяц из ?month=YYYY-MM — по DebtSettlement.created_at '
                   '(когда произошло погашение, не когда был начислен сам долг).'
    )
    outstanding_total = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='Остаток к погашению — «живая» сумма, не зависит от month.'
    )
    tariff_outstanding = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_outstanding = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_by_month = ServiceFeeDebtMonthSerializer(many=True)
    is_blocked = serializers.BooleanField()
    paid_total = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='Погашено реальной оплатой (DebtSettlement.settled_via=payment).'
    )
    marked_paid_by_superuser_total = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Отмечено оплаченным суперпользователем (деньги получены напрямую, вне системы).'
    )
    written_off_total = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Списано суперпользователем без оплаты (прощено) — реальная потеря платформы.'
    )
    written_off_this_month = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='То же, но за календарный месяц из ?month=YYYY-MM — по DebtSettlement.created_at.'
    )


class ResourceCountsSerializer(serializers.Serializer):
    hotels = serializers.IntegerField()
    units = serializers.IntegerField()
    services = serializers.IntegerField()


class BookingCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    awaiting_payment = serializers.IntegerField()
    pending = serializers.IntegerField()
    confirmed = serializers.IntegerField()
    canceled = serializers.IntegerField()
    completed = serializers.IntegerField()


class RevenueSerializer(serializers.Serializer):
    """
    manual_bookings_* — реальный доход ВЛАДЕЛЬЦА за проживание (Payment,
    payment_type=manual — оплата гостем напрямую владельцу, мимо платформы;
    см. payments.services.record_manual_booking_payment/
    record_additional_manual_payment/_create_manual_payment). Платформа
    стоимость проживания никогда не касается — не важно, создана бронь
    вручную или через виджет.

    service_fee_* /service_fee_pending — это НЕ доход владельца, а
    собственная выручка ПЛАТФОРМЫ: сервисный сбор, который гость платит
    через виджет за сам факт бронирования (Payment, payment_type=service_fee —
    единственное, что реально проходит через наш эквайринг). Показывается
    отдельно, намеренно не складывается с manual_bookings_* — разные, не
    связанные друг с другом деньги.

    Для каждого из двух потоков (manual/service_fee) — три среза, и total, и
    this_month:
    - *_gross_* — всё когда-либо реально оплаченное (Payment.paid_at не
      пуст), включая то, что потом было возвращено (полностью или частично) —
      по paid_at.
    - *_refunded_* — Payment.refunded_amount, по refunded_at (не по текущему
      статусу платежа) — чтобы возврат учитывался в месяце, когда он реально
      произошёл, а не задним числом "стирал" сумму из месяца оплаты.
    - manual_bookings_*/service_fee_collected(_this_month) — net = gross -
      refunded. *_this_month — это НЕ "сколько из оплаченного в том месяце
      осталось сейчас" (эта цифра "плыла" бы при возврате позже даты
      оплаты), а кассовый метод: приток минус отток за календарный месяц.
    """
    manual_bookings_gross_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_gross_this_month = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_refunded_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_refunded_this_month = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_total = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='Net = manual_bookings_gross_total - manual_bookings_refunded_total.'
    )
    manual_bookings_this_month = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Net за календарный месяц из параметра ?month=YYYY-MM запроса /dashboard/stats/, '
                   'либо за текущий месяц, если параметр не передан.'
    )
    service_fee_gross_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_gross_this_month = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_refunded_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_refunded_this_month = serializers.DecimalField(max_digits=12, decimal_places=2)
    service_fee_collected = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='Net = service_fee_gross_total - service_fee_refunded_total.'
    )
    service_fee_collected_this_month = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Net за календарный месяц из параметра ?month=YYYY-MM запроса /dashboard/stats/, '
                   'либо за текущий месяц, если параметр не передан.'
    )
    service_fee_pending = serializers.DecimalField(max_digits=12, decimal_places=2)
    amount_due_total = serializers.DecimalField(
        max_digits=12, decimal_places=2,
        help_text='Остаток к оплате (Booking.get_amount_due()) по всем действующим (не canceled) '
                   'бронях владельца — «живая» текущая сумма, не зависит от параметра month.'
    )
    currency = serializers.CharField(help_text='Валюта всех сумм выше — accounts.User.currency владельца')


class OccupancySerializer(serializers.Serializer):
    """
    Занятость доступных пользователю юнитов. Единственный блок сводки,
    который подстраивается под параметр ?month=YYYY-MM запроса
    /dashboard/stats/: без него — скользящее окно "сегодня + days дней
    вперёд" (режим "за всё время" на фронте), с ним — весь указанный
    календарный месяц целиком (прошлый/будущий — не важно). horizon_days —
    длина этого периода в днях (либо days из запроса, либо число дней в
    выбранном месяце).
    """
    percent = serializers.FloatField()
    occupied_unit_nights = serializers.IntegerField()
    total_unit_nights = serializers.IntegerField()
    horizon_days = serializers.IntegerField()


class UnpricedUnitSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class DashboardWarningsSerializer(serializers.Serializer):
    """
    unpriced_units — юниты, у которых ни один активный тариф "от стойки" не
    покрывает ценой весь горизонт (bookings.utils.get_units_without_full_price_coverage) —
    сигнал владельцу проставить цены заранее, до того как гость упрётся в отказ.
    """
    unpriced_units = UnpricedUnitSerializer(many=True)
    horizon_days = serializers.IntegerField()


class DashboardStatsSerializer(serializers.Serializer):
    """Общая сводка для владельца: подписка, счётчики объектов, брони, выручка."""
    subscription = SubscriptionStatusSerializer()
    balance = serializers.DecimalField(max_digits=10, decimal_places=2)
    debt = DebtSerializer()
    counts = ResourceCountsSerializer()
    bookings = BookingCountsSerializer()
    bookings_this_month = BookingCountsSerializer(
        help_text='Брони, СОЗДАННЫЕ (created_at) за календарный месяц из параметра ?month=YYYY-MM, '
                   'либо за текущий месяц, если параметр не передан. В отличие от bookings — не all-time.'
    )
    revenue = RevenueSerializer()
    occupancy = OccupancySerializer()
    warnings = DashboardWarningsSerializer()


class UpcomingBookingsSerializer(serializers.Serializer):
    """Ближайшие заезды и выезды (для виджета на дашборде)."""
    check_ins = BookingSerializer(many=True)
    check_outs = BookingSerializer(many=True)