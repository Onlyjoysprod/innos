from django.contrib import admin
from django.utils.html import format_html
from django.db import models
from django.db.models import Q
from .models import Guest, Booking, BookingGuest, BookingService
from .filters import BookingOwnerFilter, BookingUnitFilter
from units.models import Unit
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
        'citizenship', 'document_type', 'booking_count', 'created_at'
    ]
    list_filter = ['created_at', 'gender', 'citizenship', 'document_type']
    search_fields = ['first_name', 'last_name', 'middle_name', 'email', 'phone', 'document_number']
    list_display_links = ['id', 'first_name']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

    def booking_count(self, obj):
        return obj.booking_guests.count()

    booking_count.short_description = 'Бронирований'


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'booking_number', 'get_bookable', 'get_owner', 'get_main_guest', 'check_in', 'check_out',
        'guests_count', 'total_price', 'is_manual', 'source', 'get_channel', 'colored_status',
        'cancellation_requested_at', 'created_at'
    ]
    list_filter = [
        'status', 'source', 'is_manual', 'check_in', 'check_out', 'created_at',
        BookingOwnerFilter, BookingUnitFilter,
    ]
    search_fields = [
        'booking_number', 'unit__name', 'unit__hotel__name',
        'booking_guests__guest__first_name', 'booking_guests__guest__last_name', 'booking_guests__guest__email',
        'comment'
    ]
    list_display_links = ['id']
    readonly_fields = [
        'booking_number', 'total_price', 'actual_check_in_at', 'actual_check_out_at',
        'cancellation_requested_at', 'created_at', 'updated_at'
    ]
    ordering = ['-created_at']
    inlines = [BookingGuestInline, BookingServiceInline]
    autocomplete_fields = ['unit']

    fieldsets = (
        ('Бронирование', {
            'fields': (
                'booking_number', 'unit', 'check_in', 'check_out', 'guests_count',
                'source', 'channel_connection', 'is_manual',
            )
        }),
        ('Финансы', {
            'fields': ('total_price',)
        }),
        ('Статус', {
            'fields': (
                'status', 'cancellation_reason', 'cancellation_comment', 'cancellation_requested_at',
                'actual_check_in_at', 'actual_check_out_at', 'comment',
            )
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def get_bookable(self, obj):
        if obj.unit.hotel_id:
            return f"Отель: {obj.unit.hotel.name} → {obj.unit.name}"
        return f"Самостоятельная единица: {obj.unit.name}"

    get_bookable.short_description = 'Объект'

    def get_owner(self, obj):
        return obj.unit.user.username if obj.unit.user else "-"

    get_owner.short_description = 'Владелец'

    def get_main_guest(self, obj):
        main = next((bg for bg in obj.booking_guests.all() if bg.is_main), None)
        return str(main.guest) if main and main.guest_id else "-"

    get_main_guest.short_description = 'Гость'

    def get_channel(self, obj):
        return obj.channel_connection.channel.name if obj.channel_connection_id else "-"

    get_channel.short_description = 'Канал продаж'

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
        updated = queryset.update(status='canceled', cancellation_reason='owner')
        self.message_user(request, f'{updated} бронирований отменено.')

    cancel_bookings.short_description = 'Отменить выбранные бронирования'

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "unit":
            user_id = request.GET.get('user_id')
            if user_id:
                kwargs["queryset"] = Unit.objects.filter(Q(hotel__user_id=user_id) | Q(owner_id=user_id))
        return super().formfield_for_foreignkey(db_field, request, **kwargs)