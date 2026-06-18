from django.contrib import admin
from django.utils.html import format_html
from django.db import models
from .models import Guest, Booking, BookingGuest, BookingService
from hotels.models import Room
from apartments.models import Apartment
from services.models import Service


class BookingGuestInline(admin.TabularInline):
    model = BookingGuest
    extra = 1
    fields = ['guest', 'is_main']
    autocomplete_fields = ['guest']
    show_change_link = True


class BookingServiceInline(admin.TabularInline):
    model = BookingService
    extra = 1
    fields = ['service', 'quantity', 'price_at_booking']
    autocomplete_fields = ['service']
    readonly_fields = ['price_at_booking']
    show_change_link = True


@admin.register(Guest)
class GuestAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'first_name', 'last_name', 'email', 'phone',
        'booking_count', 'created_at'
    ]
    list_filter = ['created_at']
    search_fields = ['first_name', 'last_name', 'email', 'phone']
    list_display_links = ['id', 'first_name']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

    def booking_count(self, obj):
        return obj.booking_guests.count()

    booking_count.short_description = 'Бронирований'


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'get_bookable', 'get_owner', 'guest', 'check_in', 'check_out',
        'guests_count', 'total_price', 'colored_status', 'created_at'
    ]
    list_filter = [
        'status', 'check_in', 'check_out', 'created_at',
        'room__hotel__user',
        'apartment__user',
    ]
    search_fields = [
        'room__name', 'room__hotel__name',
        'apartment__name',
        'guest__first_name', 'guest__last_name', 'guest__email',
        'comment'
    ]
    list_display_links = ['id']
    readonly_fields = ['total_price', 'created_at', 'updated_at']
    ordering = ['-created_at']
    inlines = [BookingGuestInline, BookingServiceInline]
    autocomplete_fields = ['guest', 'room', 'apartment']

    fieldsets = (
        ('Бронирование', {
            'fields': ('room', 'apartment', 'guest', 'check_in', 'check_out', 'guests_count')
        }),
        ('Финансы', {
            'fields': ('total_price',)
        }),
        ('Статус', {
            'fields': ('status', 'comment')
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def get_bookable(self, obj):
        if obj.room:
            return f"Отель: {obj.room.hotel.name} → {obj.room.name}"
        elif obj.apartment:
            return f"Апартаменты: {obj.apartment.name}"
        return "-"

    get_bookable.short_description = 'Объект'

    def get_owner(self, obj):
        if obj.room:
            return obj.room.hotel.user.username
        elif obj.apartment:
            return obj.apartment.user.username
        return "-"

    get_owner.short_description = 'Владелец'

    def get_status_color(self, obj):
        colors = {
            'pending': 'orange',
            'confirmed': 'green',
            'canceled': 'red',
            'completed': 'blue',
        }
        return colors.get(obj.status, 'gray')

    def colored_status(self, obj):
        color = self.get_status_color(obj)
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            obj.get_status_display()
        )

    colored_status.short_description = 'Статус'

    actions = ['confirm_bookings', 'cancel_bookings']

    def confirm_bookings(self, request, queryset):
        updated = queryset.update(status='confirmed')
        self.message_user(request, f'{updated} бронирований подтверждено.')

    confirm_bookings.short_description = 'Подтвердить выбранные бронирования'

    def cancel_bookings(self, request, queryset):
        updated = queryset.update(status='canceled')
        self.message_user(request, f'{updated} бронирований отменено.')

    cancel_bookings.short_description = 'Отменить выбранные бронирования'

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "room":
            user_id = request.GET.get('user_id')
            if user_id:
                kwargs["queryset"] = Room.objects.filter(hotel__user_id=user_id)
        elif db_field.name == "apartment":
            user_id = request.GET.get('user_id')
            if user_id:
                kwargs["queryset"] = Apartment.objects.filter(user_id=user_id)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)