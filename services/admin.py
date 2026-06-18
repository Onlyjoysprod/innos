from django.contrib import admin
from django.utils.html import format_html
from .models import Service


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'get_owner', 'get_parent',
        'price', 'is_active', 'created_at'
    ]
    list_filter = ['is_active', 'created_at']
    search_fields = ['name', 'description', 'apartment__name']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['user', 'apartment']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'description', 'price')
        }),
        ('Привязка к апартаментам', {
            'fields': ('apartment',)
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def get_owner(self, obj):
        return obj.user.username if obj.user else '-'

    get_owner.short_description = 'Владелец'

    def get_parent(self, obj):
        if obj.apartment:
            return f"Апартаменты: {obj.apartment.name}"
        return "Общая услуга (привязывается к номерам)"

    get_parent.short_description = 'Привязана к'