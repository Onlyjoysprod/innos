# dashboard/serializers.py

from rest_framework import serializers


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