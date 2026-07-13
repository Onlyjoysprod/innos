# sales_channels/admin.py

from django.contrib import admin
from .models import SalesChannel, ChannelConnection, UnitChannelMapping


class UnitChannelMappingInline(admin.TabularInline):
    model = UnitChannelMapping
    extra = 1
    fields = ['unit', 'external_unit_id', 'external_rate_id', 'is_active']
    autocomplete_fields = ['unit']
    show_change_link = True


@admin.register(SalesChannel)
class SalesChannelAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'slug', 'is_active', 'handler_class', 'created_at']
    list_filter = ['is_active']
    search_fields = ['name', 'slug']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(ChannelConnection)
class ChannelConnectionAdmin(admin.ModelAdmin):
    list_display = ['id', 'user', 'channel', 'external_property_id', 'is_active', 'created_at']
    list_filter = ['channel', 'is_active', 'created_at']
    search_fields = ['user__username', 'channel__name', 'external_property_id']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['user', 'channel']
    inlines = [UnitChannelMappingInline]


@admin.register(UnitChannelMapping)
class UnitChannelMappingAdmin(admin.ModelAdmin):
    list_display = ['id', 'unit', 'connection', 'external_unit_id', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['unit__name', 'connection__user__username']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['unit', 'connection']
