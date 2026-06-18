from django.contrib import admin
from .models import Hotel, Room, Service, RoomService


class RoomInline(admin.TabularInline):
    """
    Номера внутри отеля (показывает таблицей)
    """
    model = Room
    extra = 1
    fields = ['name', 'price_per_night', 'capacity', 'is_available']
    show_change_link = True


class ServiceInline(admin.TabularInline):
    """
    Услуги внутри отеля
    """
    model = Service
    extra = 1
    fields = ['name', 'price', 'is_active']
    show_change_link = True


class RoomServiceInline(admin.TabularInline):
    """
    Услуги, привязанные к номеру (многие ко многим)
    """
    model = RoomService
    extra = 1
    fields = ['service', 'is_available']
    autocomplete_fields = ['service']
    show_change_link = True


@admin.register(Hotel)
class HotelAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'user', 'city', 'country', 'is_active', 'created_at']
    list_filter = ['is_active', 'city', 'country', 'created_at']
    search_fields = ['name', 'address', 'city', 'country', 'user__username', 'user__email']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']

    # Подгружаем номера и услуги прямо на странице отеля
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


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'hotel', 'price_per_night', 'capacity', 'is_available', 'created_at']
    list_filter = ['is_available', 'capacity', 'created_at']
    search_fields = ['name', 'description', 'hotel__name', 'hotel__user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']

    # Показываем услуги для номера
    inlines = [RoomServiceInline]

    fieldsets = (
        ('Номер', {
            'fields': ('hotel', 'name', 'description')
        }),
        ('Цена и вместимость', {
            'fields': ('price_per_night', 'capacity')
        }),
        ('Статус', {
            'fields': ('is_available', 'created_at', 'updated_at')
        }),
    )


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'hotel', 'price', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['name', 'description', 'hotel__name', 'hotel__user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(RoomService)
class RoomServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'room', 'service', 'is_available', 'created_at']
    list_filter = ['is_available', 'created_at']
    search_fields = ['room__name', 'service__name']
    list_display_links = ['id']
    readonly_fields = ['created_at']