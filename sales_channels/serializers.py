# sales_channels/serializers.py

from django.db.models import Q
from rest_framework import serializers
from core.permissions import get_effective_owner
from units.models import Unit
from .models import SalesChannel, ChannelConnection, UnitChannelMapping


class SalesChannelSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalesChannel
        fields = ['id', 'name', 'slug', 'is_active']


class ChannelConnectionSerializer(serializers.ModelSerializer):
    channel_name = serializers.CharField(source='channel.name', read_only=True)

    class Meta:
        model = ChannelConnection
        fields = [
            'id', 'channel', 'channel_name', 'credentials', 'external_property_id',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'credentials': {'write_only': True},  # ключи API не отдаём обратно в ответах
        }


class UnitChannelMappingSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitChannelMapping
        fields = [
            'id', 'connection', 'unit', 'external_unit_id', 'external_rate_id',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        self.fields['unit'].queryset = Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner))
        self.fields['connection'].queryset = ChannelConnection.objects.filter(user=owner)
