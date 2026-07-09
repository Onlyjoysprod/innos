# dashboard/serializers.py

from rest_framework import serializers
from bookings.serializers import BookingSerializer


class RoomAvailabilitySerializer(serializers.Serializer):
    """Сериализатор для номера с его доступностью."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    availability = serializers.DictField(child=serializers.BooleanField())


class HotelCalendarSerializer(serializers.Serializer):
    """Сериализатор для отеля с его номерами и доступностью."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    rooms = RoomAvailabilitySerializer(many=True)


class ApartmentAvailabilitySerializer(serializers.Serializer):
    """Сериализатор для апартаментов с доступностью."""
    id = serializers.IntegerField()
    name = serializers.CharField()
    availability = serializers.DictField(child=serializers.BooleanField())


class DashboardCalendarSerializer(serializers.Serializer):
    """Главный сериализатор для ответа календаря."""
    hotels = HotelCalendarSerializer(many=True, required=False)
    apartments = ApartmentAvailabilitySerializer(many=True, required=False)


class SubscriptionStatusSerializer(serializers.Serializer):
    tariff = serializers.CharField(allow_null=True)
    is_active = serializers.BooleanField()
    expires_at = serializers.DateTimeField(allow_null=True)
    days_remaining = serializers.IntegerField(allow_null=True)
    auto_renew = serializers.BooleanField()


class ResourceCountsSerializer(serializers.Serializer):
    hotels = serializers.IntegerField()
    apartments = serializers.IntegerField()
    rooms = serializers.IntegerField()
    services = serializers.IntegerField()


class BookingCountsSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    pending = serializers.IntegerField()
    confirmed = serializers.IntegerField()
    canceled = serializers.IntegerField()
    completed = serializers.IntegerField()


class RevenueSerializer(serializers.Serializer):
    """Выручка от гостей (оплаты броней), без учёта оплаты подписки платформе."""
    total_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    this_month_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    pending_amount = serializers.DecimalField(max_digits=12, decimal_places=2)


class DashboardStatsSerializer(serializers.Serializer):
    """Общая сводка для владельца: подписка, счётчики объектов, брони, выручка."""
    subscription = SubscriptionStatusSerializer()
    balance = serializers.DecimalField(max_digits=10, decimal_places=2)
    counts = ResourceCountsSerializer()
    bookings = BookingCountsSerializer()
    revenue = RevenueSerializer()


class UpcomingBookingsSerializer(serializers.Serializer):
    """Ближайшие заезды и выезды (для виджета на дашборде)."""
    check_ins = BookingSerializer(many=True)
    check_outs = BookingSerializer(many=True)