# dashboard/serializers.py

from rest_framework import serializers
from bookings.serializers import BookingSerializer


class UnitAvailabilitySerializer(serializers.Serializer):
    """Сериализатор для бронируемой единицы с её доступностью."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    availability = serializers.DictField(child=serializers.BooleanField())


class HotelCalendarSerializer(serializers.Serializer):
    """Сериализатор для отеля с его единицами и доступностью."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    units = UnitAvailabilitySerializer(many=True)


class DashboardCalendarSerializer(serializers.Serializer):
    """Главный сериализатор для ответа календаря."""
    hotels = HotelCalendarSerializer(many=True, required=False)
    standalone_units = UnitAvailabilitySerializer(many=True, required=False)


class SubscriptionStatusSerializer(serializers.Serializer):
    tariff = serializers.CharField(allow_null=True)
    is_active = serializers.BooleanField()
    expires_at = serializers.DateTimeField(allow_null=True)
    days_remaining = serializers.IntegerField(allow_null=True)
    auto_renew = serializers.BooleanField()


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
    Выручка владельца, без учёта оплаты подписки платформе.

    total_paid/this_month_paid/pending_amount — деньги, реально прошедшие
    через сервис (Payment, payment_type in deposit/full).

    manual_bookings_total/manual_bookings_this_month — сумма броней,
    созданных вручную (гость платит владельцу напрямую, мимо сервиса).
    Это тоже доход владельца, просто сервис его не видел и не проводил —
    поэтому фронт может показывать эти суммы отдельным полем (детализация
    "откуда деньги") и/или включать в общий доход через total_combined.

    total_combined/this_month_combined — сумма двух источников выше, для
    переключателя "весь доход владельца" vs "доход через сервис".

    commission_from_manual_bookings — зафиксированная (не списанная с
    баланса) комиссия платформы по ручным броням, см.
    payments.services.record_manual_booking_commission.
    """
    total_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    this_month_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    pending_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_total = serializers.DecimalField(max_digits=12, decimal_places=2)
    manual_bookings_this_month = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_combined = serializers.DecimalField(max_digits=12, decimal_places=2)
    this_month_combined = serializers.DecimalField(max_digits=12, decimal_places=2)
    commission_from_manual_bookings = serializers.DecimalField(max_digits=12, decimal_places=2)


class OccupancySerializer(serializers.Serializer):
    """Занятость доступных пользователю юнитов за ближайшее окно (horizon_days)."""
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
    counts = ResourceCountsSerializer()
    bookings = BookingCountsSerializer()
    revenue = RevenueSerializer()
    occupancy = OccupancySerializer()
    warnings = DashboardWarningsSerializer()


class UpcomingBookingsSerializer(serializers.Serializer):
    """Ближайшие заезды и выезды (для виджета на дашборде)."""
    check_ins = BookingSerializer(many=True)
    check_outs = BookingSerializer(many=True)