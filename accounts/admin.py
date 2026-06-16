from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, Tariff


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = ['name', 'max_hotels', 'max_rooms', 'max_services', 'monthly_price', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name']


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ['username', 'email', 'phone', 'company_name', 'tariff', 'is_active']
    list_filter = ['is_active', 'tariff']
    search_fields = ['username', 'email', 'phone', 'company_name']
    fieldsets = UserAdmin.fieldsets + (
        ('Дополнительная информация', {
            'fields': ('phone', 'avatar', 'company_name', 'tariff'),
        }),
    )