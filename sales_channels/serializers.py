# sales_channels/serializers.py

from django.conf import settings
from django.db.models import Q
from django.urls import reverse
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
    webhook_url = serializers.SerializerMethodField(
        help_text='Полный URL для настройки исходящего вебхука на стороне канала — содержит '
                   'webhook_secret этого подключения, показывать только владельцу.'
    )

    class Meta:
        model = ChannelConnection
        fields = [
            'id', 'channel', 'channel_name', 'credentials', 'external_property_id',
            'webhook_url', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'credentials': {'write_only': True},  # ключи API не отдаём обратно в ответах
        }

    def get_webhook_url(self, obj) -> str:
        path = reverse('channel-webhook', kwargs={'channel_slug': obj.channel.slug, 'webhook_secret': obj.webhook_secret})
        return f'{settings.BASE_URL}{path}'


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
