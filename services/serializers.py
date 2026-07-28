from rest_framework import serializers
from .models import Service


class ServiceSerializer(serializers.ModelSerializer):
    currency = serializers.SerializerMethodField(help_text='Валюта price — accounts.User.currency владельца')

    class Meta:
        model = Service
        fields = '__all__'
        read_only_fields = ['user', 'created_at', 'updated_at']

    def get_currency(self, obj) -> str:
        return obj.user.currency


class PublicServiceSerializer(serializers.ModelSerializer):
    """Публичное представление услуги — без владельца, для гостя (виджет) и превью включённых/доп. услуг."""
    class Meta:
        model = Service
        fields = ['id', 'name', 'description', 'price']