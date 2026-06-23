# apartments/admin.py

from django.contrib import admin
from .models import Apartment, ApartmentPrice, ApartmentService
from services.models import Service
from uploads.admin import UploadInline


class ApartmentPriceInline(admin.TabularInline):
    model = ApartmentPrice
    extra = 1
    fields = ['price', 'start_date', 'end_date', 'is_active']
    show_change_link = True


class ApartmentServiceInline(admin.TabularInline):
    """Услуги, привязанные к апартаментам"""
    model = ApartmentService
    extra = 1
    fields = ['service', 'is_available']
    autocomplete_fields = ['service']
    show_change_link = True


@admin.register(Apartment)
class ApartmentAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'user', 'city', 'country', 'capacity', 'is_active', 'booking_count', 'created_at'
    ]
    list_filter = ['is_active', 'city', 'country', 'created_at']
    search_fields = ['name', 'address', 'city', 'country', 'user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['user']
    inlines = [ApartmentPriceInline, ApartmentServiceInline, UploadInline]

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'description')
        }),
        ('Адрес', {
            'fields': ('address', 'city', 'country')
        }),
        ('Цена и вместимость', {
            'fields': ('base_price', 'capacity')
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def booking_count(self, obj):
        from bookings.models import Booking
        return Booking.objects.filter(apartment=obj).count()

    booking_count.short_description = 'Бронирований'


@admin.register(ApartmentPrice)
class ApartmentPriceAdmin(admin.ModelAdmin):
    list_display = ['id', 'apartment', 'get_owner', 'price', 'start_date', 'end_date', 'is_active']
    list_filter = ['is_active', 'start_date', 'end_date']
    search_fields = ['apartment__name']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['apartment']
    ordering = ['apartment', 'start_date']

    def get_owner(self, obj):
        return obj.apartment.user.username

    get_owner.short_description = 'Владелец'


@admin.register(ApartmentService)
class ApartmentServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'apartment', 'service', 'get_owner', 'is_available', 'created_at']
    list_filter = ['is_available', 'created_at']
    search_fields = ['apartment__name', 'service__name']
    list_display_links = ['id']
    readonly_fields = ['created_at']
    autocomplete_fields = ['apartment', 'service']

    def get_owner(self, obj):
        return obj.apartment.user.username

    get_owner.short_description = 'Владелец'