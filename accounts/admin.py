# accounts/admin.py

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.urls import reverse
from django.utils.html import format_html
from .models import User, Tariff, TariffPlan, Transaction, TariffAddon, TariffAddonPrice, UserTariffAddon
from hotels.models import Hotel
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


@admin.register(TariffPlan)
class TariffPlanAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'max_hotels', 'max_units', 'max_services', 'max_managers',
        'max_sales_channels', 'max_widgets', 'max_email_templates', 'max_rate_plans',
        'negative_balance_limit', 'monthly_service_fee_bonus_threshold',
        'is_trial', 'is_recommended',
    ]
    list_filter = ['is_trial', 'is_recommended']
    search_fields = ['name']
    ordering = ['name']
    filter_horizontal = ['addons']


class TariffAddonPriceInline(admin.TabularInline):
    model = TariffAddonPrice
    extra = 0
    autocomplete_fields = ['addon']


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = ['name', 'plan', 'price', 'duration_days', 'is_for_all', 'is_active']
    list_filter = ['is_active', 'is_for_all', 'plan']
    search_fields = ['name']
    ordering = ['-created_at']
    autocomplete_fields = ['plan']
    inlines = [TariffAddonPriceInline]


@admin.register(TariffAddon)
class TariffAddonAdmin(admin.ModelAdmin):
    list_display = ['name', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name']


@admin.register(UserTariffAddon)
class UserTariffAddonAdmin(admin.ModelAdmin):
    list_display = ['owner', 'addon', 'activated_at', 'deactivated_at', 'debt']
    list_filter = ['addon']
    search_fields = ['owner__username']
    readonly_fields = ['activated_at']
    autocomplete_fields = ['owner', 'addon']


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

    # save_model не переопределяем: Transaction.save() сам обновляет
    # User.balance (раньше здесь дублировалось то же изменение вручную,
    # из-за чего баланс задваивался при создании транзакции через admin).


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = [
        'id', 'username', 'email', 'phone', 'company_name',
        'tariff', 'subscription_expires_at', 'balance', 'credit_enabled', 'get_platform_commission',
        'hotel_count', 'add_hotel_link', 'is_active', 'created_at'
    ]

    list_filter = ['is_active', 'credit_enabled', 'tariff', 'date_joined']
    search_fields = ['username', 'first_name', 'last_name', 'email', 'phone', 'company_name']

    list_display_links = ['id', 'username']
    readonly_fields = ['last_login', 'date_joined', 'created_at', 'updated_at', 'balance']

    inlines = [
        TransactionInline,
        HotelInline,
    ]

    fieldsets = (
        ('Основная информация', {
            'fields': (
                'username', 'first_name', 'last_name',
                'email', 'phone', 'company_name'
            )
        }),
        ('Юридические данные', {
            'fields': ('legal_name', 'inn', 'ogrn', 'legal_address'),
            'classes': ('collapse',)
        }),
        ('Локализация и финансы', {
            'fields': ('timezone', 'currency', 'language', 'check_in_time', 'check_out_time'),
            'description': 'Значение по умолчанию для всех отелей/единиц аккаунта — '
                           'валюта едина на весь аккаунт без переопределения.'
        }),
        ('Тариф и баланс', {
            'fields': ('tariff', 'subscription_expires_at', 'balance', 'credit_enabled')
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