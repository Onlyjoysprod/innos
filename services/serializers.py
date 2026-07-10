from rest_framework import serializers
from .models import Service


class ServiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Service
        fields = '__all__'
        read_only_fields = ['user', 'created_at', 'updated_at']


class PublicServiceSerializer(serializers.ModelSerializer):
    """Публичное представление услуги — без владельца, для гостя (виджет) и превью включённых/доп. услуг."""
    class Meta:
        model = Service
        fields = ['id', 'name', 'description', 'price']