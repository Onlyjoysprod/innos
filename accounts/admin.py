from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.urls import reverse
from django.utils.html import format_html
from .models import User, Tariff, Transaction
from hotels.models import Hotel
from apartments.models import Apartment


class TransactionInline(admin.TabularInline):
    model = Transaction
    extra = 0
    fields = ['amount', 'transaction_type', 'description', 'created_at']
    readonly_fields = ['amount', 'transaction_type', 'description', 'created_at']
    can_delete = False
    show_change_link = False
    ordering = ['-created_at']
    max_num = 10

    def has_add_permission(self, request, obj=None):
        return False


class HotelInline(admin.TabularInline):
    model = Hotel
    extra = 0
    fields = ['name', 'city', 'country', 'is_active', 'created_at']
    readonly_fields = ['created_at']
    show_change_link = True
    ordering = ['-created_at']


class ApartmentInline(admin.TabularInline):
    model = Apartment
    extra = 0
    fields = ['name', 'city', 'country', 'base_price', 'capacity', 'is_active', 'created_at']
    readonly_fields = ['created_at']
    show_change_link = True
    ordering = ['-created_at']


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = ['name', 'max_hotels', 'max_apartments', 'max_rooms', 'max_services', 'monthly_price', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name']
    ordering = ['-created_at']


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ['user', 'amount', 'transaction_type', 'description', 'created_at']
    list_filter = ['transaction_type', 'created_at', 'user']
    search_fields = ['user__username', 'description']
    readonly_fields = ['created_at']
    list_display_links = ['user']
    list_per_page = 20
    ordering = ['-created_at']
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return True

    def has_change_permission(self, request, obj=None):
        if obj:
            return False
        return True

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = [
        'id', 'username', 'email', 'phone', 'company_name',
        'tariff', 'balance', 'hotel_count', 'apartment_count',
        'add_hotel_link', 'add_apartment_link', 'is_active'
    ]
    list_filter = ['is_active', 'tariff', 'date_joined']
    search_fields = ['username', 'email', 'phone', 'company_name']
    list_display_links = ['id', 'username']
    readonly_fields = ['last_login', 'date_joined', 'balance']

    inlines = [
        TransactionInline,
        HotelInline,
        ApartmentInline,
    ]

    fieldsets = (
        ('Основная информация', {
            'fields': ('username', 'password', 'email', 'phone', 'company_name')
        }),
        ('Тариф и баланс', {
            'fields': ('tariff', 'balance')
        }),
        ('Статус', {
            'fields': ('is_active', 'is_staff', 'is_superuser')
        }),
        ('Системная информация', {
            'fields': ('last_login', 'date_joined'),
            'classes': ('collapse',)
        }),
    )

    def hotel_count(self, obj):
        return obj.hotels.count()

    hotel_count.short_description = 'Отелей'

    def apartment_count(self, obj):
        return obj.apartments.count()

    apartment_count.short_description = 'Апартаментов'

    def add_hotel_link(self, obj):
        """Кнопка для создания отеля от имени этого пользователя"""
        url = reverse('admin:hotels_hotel_add') + f'?user_id={obj.id}'
        return format_html(
            '<a class="button" href="{}" style="background: #79aec8; color: white; padding: 2px 8px; border-radius: 4px; text-decoration: none;">➕ Отель</a>',
            url
        )

    add_hotel_link.short_description = 'Добавить отель'

    def add_apartment_link(self, obj):
        """Кнопка для создания апартаментов от имени этого пользователя"""
        url = reverse('admin:apartments_apartment_add') + f'?user_id={obj.id}'
        return format_html(
            '<a class="button" href="{}" style="background: #79aec8; color: white; padding: 2px 8px; border-radius: 4px; text-decoration: none;">➕ Апартаменты</a>',
            url
        )

    add_apartment_link.short_description = 'Добавить апартаменты'