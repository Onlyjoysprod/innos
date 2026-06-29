from rest_framework import serializers
from .models import Hotel, Room, RoomPrice, RoomService
from services.models import Service


class HotelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Hotel
        fields = '__all__'
        read_only_fields = ['user', 'created_at', 'updated_at']


class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class RoomPriceSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomPrice
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class RoomServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(source='service.price', max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = RoomService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']
