from rest_framework import serializers
from .models import Apartment, ApartmentPrice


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