# accounts/admin.py

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.urls import reverse
from django.utils.html import format_html
from .models import User, Tariff, Transaction
from hotels.models import Hotel
from apartments.models import Apartment
from payments.models import PlatformCommission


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
    """Апартаменты внутри пользователя"""
    model = Apartment
    extra = 0
    fields = ['name', 'city', 'country', 'capacity', 'is_active', 'created_at']
    readonly_fields = ['created_at']
    show_change_link = True
    ordering = ['-created_at']


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'max_hotels', 'max_apartments', 'max_rooms', 'max_services',
        'price', 'duration_days', 'is_trial', 'is_for_all', 'is_active'
    ]
    list_filter = ['is_active', 'is_trial', 'is_for_all']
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

    def save_model(self, request, obj, form, change):
        if not change:
            if obj.transaction_type in ['deposit', 'refund']:
                obj.user.balance += obj.amount
            elif obj.transaction_type in ['withdrawal', 'subscription']:
                obj.user.balance -= obj.amount
            obj.user.save()
        super().save_model(request, obj, form, change)


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = [
        'id', 'username', 'email', 'phone', 'company_name',
        'tariff', 'subscription_expires_at', 'balance', 'get_platform_commission',
        'hotel_count', 'apartment_count', 'add_hotel_link',
        'add_apartment_link', 'is_active', 'created_at'
    ]

    list_filter = ['is_active', 'tariff', 'date_joined']
    search_fields = ['username', 'first_name', 'last_name', 'email', 'phone', 'company_name']

    list_display_links = ['id', 'username']
    readonly_fields = ['last_login', 'date_joined', 'created_at', 'updated_at', 'balance']

    inlines = [
        TransactionInline,
        HotelInline,
        ApartmentInline,
    ]

    fieldsets = (
        ('Основная информация', {
            'fields': (
                'username', 'first_name', 'last_name',
                'email', 'phone', 'company_name'
            )
        }),
        ('Тариф и баланс', {
            'fields': ('tariff', 'subscription_expires_at', 'balance')
        }),
        ('Комиссия платформы', {
            'fields': ('platform_commission',)
        }),
        ('Статус', {
            'fields': ('is_active', 'is_staff', 'is_superuser')
        }),
        ('Системная информация', {
            'fields': ('last_login', 'date_joined', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def hotel_count(self, obj):
        return obj.hotels.count()

    hotel_count.short_description = 'Отелей'

    def apartment_count(self, obj):
        return obj.apartments.count()

    apartment_count.short_description = 'Апартаментов'

    def get_platform_commission(self, obj):
        """Показать комиссию платформы для пользователя"""
        if obj.platform_commission:
            return str(obj.platform_commission)
        return "Не установлена"

    get_platform_commission.short_description = 'Комиссия платформы'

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