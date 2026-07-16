# hotels/admin.py

from django.contrib import admin
from .models import Hotel, ManagerHotelAccess
from .filters import HotelOwnerFilter
from uploads.admin import UploadInline
from units.admin import UnitInline


@admin.register(Hotel)
class HotelAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'user', 'city', 'country', 'star_rating',
        'is_active', 'unit_count', 'booking_count', 'created_at'
    ]
    list_filter = ['is_active', 'city', 'country', 'property_type', 'created_at', HotelOwnerFilter]
    search_fields = ['name', 'address', 'city', 'country', 'user__username', 'user__email']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    inlines = [UnitInline, UploadInline]
    autocomplete_fields = ['user']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'description', 'property_type', 'star_rating', 'website')
        }),
        ('Локализация', {
            'fields': ('timezone', 'language'),
            'description': 'Пусто — наследуется от владельца. Валюта задаётся на профиле владельца целиком.'
        }),
        ('Заезд/выезд', {
            'fields': ('check_in_time', 'check_out_time')
        }),
        ('Контакты и адрес', {
            'fields': (
                'phone', 'email', 'country', 'postal_code', 'city', 'address',
                'city_latin', 'address_latin', 'latitude', 'longitude'
            )
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def unit_count(self, obj):
        return obj.units.count()

    unit_count.short_description = 'Единиц'

    def booking_count(self, obj):
        from bookings.models import Booking
        return Booking.objects.filter(unit__hotel=obj).count()

    booking_count.short_description = 'Бронирований'


@admin.register(ManagerHotelAccess)
class ManagerHotelAccessAdmin(admin.ModelAdmin):
    list_display = ['id', 'manager', 'hotel', 'created_at']
    search_fields = ['manager__username', 'hotel__name']
    list_display_links = ['id']
    autocomplete_fields = ['manager', 'hotel']
