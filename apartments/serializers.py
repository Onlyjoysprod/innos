from rest_framework import serializers
from .models import Apartment, ApartmentPrice, ApartmentService


class ApartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Apartment
        fields = '__all__'
        read_only_fields = ['user', 'created_at', 'updated_at']


class ApartmentPriceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApartmentPrice
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class ApartmentServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(source='service.price', max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = ApartmentService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']
