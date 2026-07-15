# widget/admin.py

from django.contrib import admin
from .models import Widget


@admin.register(Widget)
class WidgetAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'user', 'widget_type', 'is_active', 'created_at']
    list_filter = ['widget_type', 'is_active']
    search_fields = ['name', 'widget_key', 'user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['widget_key', 'created_at', 'updated_at']
    filter_horizontal = ['hotels', 'units', 'categories']
    autocomplete_fields = ['user']
