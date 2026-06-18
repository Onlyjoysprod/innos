from django.contrib import admin
from django.utils.html import format_html
from .models import Hotel, Room, RoomPrice, RoomService
from services.models import Service
from .filters import (
    RoomPriceOwnerFilter, RoomPriceHotelFilter, RoomPriceRoomFilter,
)


class RoomInline(admin.TabularInline):
    model = Room
    extra = 1
    fields = ['name', 'base_price', 'capacity', 'is_available']
    show_change_link = True


class RoomPriceInline(admin.TabularInline):
    model = RoomPrice
    extra = 1
    fields = ['price', 'start_date', 'end_date', 'is_active']
    show_change_link = True


class RoomServiceInline(admin.TabularInline):
    """Услуги, привязанные к номеру"""
    model = RoomService
    extra = 1
    fields = ['service', 'is_available']
    autocomplete_fields = ['service']
    show_change_link = True

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "service":
            # Показываем только услуги, созданные этим пользователем
            # (без привязки к апартаментам, так как это услуги для отелей)
            user_id = request.resolver_match.kwargs.get('object_id')
            if user_id:
                from hotels.models import Room
                room = Room.objects.filter(id=user_id).first()
                if room:
                    kwargs["queryset"] = Service.objects.filter(
                        user=room.hotel.user,
                        apartment__isnull=True
                    )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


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
    inlines = [RoomInline]
    autocomplete_fields = ['user']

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
        from bookings.models import Booking
        return Booking.objects.filter(room__hotel=obj).count()

    booking_count.short_description = 'Бронирований'


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'hotel', 'get_owner', 'base_price',
        'capacity', 'is_available', 'created_at'
    ]
    list_filter = ['is_available', 'capacity', 'created_at', 'hotel__user']
    search_fields = ['name', 'description', 'hotel__name', 'hotel__user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['hotel']
    # 👇 Добавляем inlines для управления ценами и услугами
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


@admin.register(RoomPrice)
class RoomPriceAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'room', 'get_room_owner', 'get_hotel',
        'price', 'start_date', 'end_date', 'is_active'
    ]
    list_filter = [
        'is_active', 'start_date', 'end_date',
        RoomPriceOwnerFilter,
        RoomPriceHotelFilter,
        RoomPriceRoomFilter,
    ]
    search_fields = ['room__name', 'room__hotel__name']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['room']
    ordering = ['room', 'start_date']

    def get_room_owner(self, obj):
        return obj.room.hotel.user.username

    get_room_owner.short_description = 'Владелец'

    def get_hotel(self, obj):
        return obj.room.hotel.name

    get_hotel.short_description = 'Отель'


@admin.register(RoomService)
class RoomServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'room', 'service', 'get_owner', 'is_available', 'created_at']
    list_filter = ['is_available', 'created_at']
    search_fields = ['room__name', 'service__name', 'room__hotel__name']
    list_display_links = ['id']
    readonly_fields = ['created_at']
    autocomplete_fields = ['room', 'service']

    def get_owner(self, obj):
        return obj.room.hotel.user.username

    get_owner.short_description = 'Владелец'