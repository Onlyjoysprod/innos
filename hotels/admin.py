from django.contrib import admin
from django.utils.html import format_html
from .models import (
    Hotel, Room, Service, RoomService, RoomPrice,
    Booking, Guest, BookingGuest, BookingService
)
from .filters import (
    OwnerFilter, HotelFilterByOwner, RoomFilterByHotel,
    GuestOwnerFilter, GuestHotelFilter, GuestRoomFilter,
    RoomServiceOwnerFilter, RoomServiceHotelFilter, RoomServiceRoomFilter,
    RoomPriceOwnerFilter, RoomPriceHotelFilter, RoomPriceRoomFilter,
)


# ============ Inlines ============

class RoomInline(admin.TabularInline):
    model = Room
    extra = 1
    fields = ['name', 'base_price', 'capacity', 'is_available']
    show_change_link = True


class ServiceInline(admin.TabularInline):
    model = Service
    extra = 1
    fields = ['name', 'price', 'is_active']
    show_change_link = True


class RoomPriceInline(admin.TabularInline):
    model = RoomPrice
    extra = 1
    fields = ['price', 'start_date', 'end_date', 'is_active']
    show_change_link = True


class RoomServiceInline(admin.TabularInline):
    model = RoomService
    extra = 1
    fields = ['service', 'is_available']
    autocomplete_fields = ['service']
    show_change_link = True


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


# ============ Admin classes ============

@admin.register(Hotel)
class HotelAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'user', 'city', 'country',
        'is_active', 'room_count', 'booking_count', 'created_at'
    ]
    list_filter = ['is_active', 'city', 'country', 'created_at', 'user']
    search_fields = ['name', 'address', 'city', 'country', 'user__username', 'user__email']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    inlines = [RoomInline, ServiceInline]

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'description')
        }),
        ('Контакты и адрес', {
            'fields': ('address', 'city', 'country', 'phone', 'email', 'website')
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def room_count(self, obj):
        return obj.rooms.count()

    room_count.short_description = 'Номеров'

    def booking_count(self, obj):
        return Booking.objects.filter(room__hotel=obj).count()

    booking_count.short_description = 'Бронирований'


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'hotel', 'get_owner', 'base_price',
        'capacity', 'is_available', 'created_at'
    ]
    list_filter = [
        'is_available', 'capacity', 'created_at',
        'hotel__user',  # 👈 Фильтр по владельцу
        'hotel',  # 👈 Фильтр по отелю
    ]
    search_fields = ['name', 'description', 'hotel__name', 'hotel__user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    inlines = [RoomPriceInline, RoomServiceInline]

    fieldsets = (
        ('Номер', {
            'fields': ('hotel', 'name', 'description')
        }),
        ('Цена и вместимость', {
            'fields': ('base_price', 'capacity')
        }),
        ('Статус', {
            'fields': ('is_available', 'created_at', 'updated_at')
        }),
    )

    def get_owner(self, obj):
        return obj.hotel.user.username

    get_owner.short_description = 'Владелец'


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'hotel', 'get_owner', 'price', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at', 'hotel__user']
    search_fields = ['name', 'description', 'hotel__name', 'hotel__user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']

    def get_owner(self, obj):
        return obj.hotel.user.username

    get_owner.short_description = 'Владелец'


@admin.register(RoomService)
class RoomServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'room', 'get_room_owner', 'get_hotel', 'service', 'is_available', 'created_at']
    list_filter = [
        'is_available', 'created_at',
        RoomServiceOwnerFilter,  # 👈 Владелец (каскадный)
        RoomServiceHotelFilter,  # 👈 Отель (зависит от владельца)
        RoomServiceRoomFilter,  # 👈 Номер (зависит от отеля)
    ]
    search_fields = ['room__name', 'service__name', 'room__hotel__name']
    list_display_links = ['id']
    readonly_fields = ['created_at']

    def get_room_owner(self, obj):
        return obj.room.hotel.user.username

    get_room_owner.short_description = 'Владелец'

    def get_hotel(self, obj):
        return obj.room.hotel.name

    get_hotel.short_description = 'Отель'


@admin.register(RoomPrice)
class RoomPriceAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'room', 'get_room_owner', 'get_hotel',
        'price', 'start_date', 'end_date', 'is_active'
    ]
    list_filter = [
        'is_active', 'start_date', 'end_date',
        RoomPriceOwnerFilter,  # 👈 Владелец (каскадный)
        RoomPriceHotelFilter,  # 👈 Отель (зависит от владельца)
        RoomPriceRoomFilter,  # 👈 Номер (зависит от отеля)
    ]
    search_fields = ['room__name', 'room__hotel__name']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['room', 'start_date']

    def get_room_owner(self, obj):
        return obj.room.hotel.user.username

    get_room_owner.short_description = 'Владелец'

    def get_hotel(self, obj):
        return obj.room.hotel.name

    get_hotel.short_description = 'Отель'


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'room', 'get_hotel', 'get_owner', 'check_in', 'check_out',
        'guests_count', 'total_price', 'colored_status', 'created_at'
    ]
    list_filter = [
        'status', 'check_in', 'check_out', 'created_at',
        OwnerFilter,  # 👈 Владелец (каскадный)
        HotelFilterByOwner,  # 👈 Отель (зависит от владельца)
        RoomFilterByHotel,  # 👈 Номер (зависит от отеля)
    ]
    search_fields = [
        'room__name', 'room__hotel__name',
        'booking_guests__guest__first_name',
        'booking_guests__guest__last_name',
        'booking_guests__guest__email',
        'comment'
    ]
    list_display_links = ['id']
    readonly_fields = ['total_price', 'created_at', 'updated_at']
    ordering = ['-created_at']
    inlines = [BookingGuestInline, BookingServiceInline]

    fieldsets = (
        ('Бронирование', {
            'fields': ('room', 'check_in', 'check_out', 'guests_count')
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

    def get_hotel(self, obj):
        return obj.room.hotel.name

    get_hotel.short_description = 'Отель'

    def get_owner(self, obj):
        return obj.room.hotel.user.username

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


@admin.register(Guest)
class GuestAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'first_name', 'last_name', 'email', 'phone',
        'get_hotel', 'get_owner', 'booking_count', 'created_at'
    ]
    list_filter = [
        'created_at',
        GuestOwnerFilter,  # 👈 Владелец (каскадный)
        GuestHotelFilter,  # 👈 Отель (зависит от владельца)
        GuestRoomFilter,  # 👈 Номер (зависит от отеля)
    ]
    search_fields = ['first_name', 'last_name', 'email', 'phone']
    list_display_links = ['id', 'first_name']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']

    def get_hotel(self, obj):
        booking = obj.booking_guests.first()
        if booking:
            return booking.booking.room.hotel.name
        return '-'

    get_hotel.short_description = 'Отель'

    def get_owner(self, obj):
        booking = obj.booking_guests.first()
        if booking:
            return booking.booking.room.hotel.user.username
        return '-'

    get_owner.short_description = 'Владелец отеля'

    def booking_count(self, obj):
        return obj.booking_guests.count()

    booking_count.short_description = 'Бронирований'