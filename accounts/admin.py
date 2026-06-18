from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.html import format_html
from .models import User, Tariff, Transaction
from hotels.models import Hotel


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = ['name', 'max_hotels', 'max_rooms', 'max_services', 'monthly_price', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name']
    ordering = ['-created_at']


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    """Транзакции — можно добавлять, но нельзя редактировать/удалять"""
    list_display = ['user', 'amount', 'transaction_type', 'description', 'created_at']
    list_filter = ['transaction_type', 'created_at', 'user']
    search_fields = ['user__username', 'description']
    readonly_fields = ['created_at']  # Только created_at только для чтения
    list_display_links = ['user']
    list_per_page = 20
    ordering = ['-created_at']
    date_hierarchy = 'created_at'

    # Разрешаем добавление
    def has_add_permission(self, request):
        return True

    # Запрещаем изменение существующих
    def has_change_permission(self, request, obj=None):
        if obj:  # Если это существующая транзакция
            return False
        return True  # Для новых (ещё не сохранённых) разрешаем

    # Запрещаем удаление
    def has_delete_permission(self, request, obj=None):
        return False


class TransactionInline(admin.TabularInline):
    """Транзакции внутри пользователя (только для просмотра)"""
    model = Transaction
    extra = 0
    fields = ['amount', 'transaction_type', 'description', 'created_at']
    readonly_fields = ['amount', 'transaction_type', 'description', 'created_at']
    can_delete = False
    show_change_link = False  # Убираем ссылку на изменение
    ordering = ['-created_at']
    max_num = 10

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class HotelInline(admin.TabularInline):
    """Отели внутри пользователя"""
    model = Hotel
    extra = 0
    fields = ['name', 'city', 'country', 'is_active', 'created_at']
    readonly_fields = ['created_at']
    show_change_link = True
    ordering = ['-created_at']


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ['id', 'username', 'email', 'phone', 'company_name', 'tariff', 'balance', 'hotel_count', 'is_active']
    list_filter = ['is_active', 'tariff', 'date_joined']
    search_fields = ['username', 'email', 'phone', 'company_name']
    list_display_links = ['id', 'username']
    readonly_fields = ['last_login', 'date_joined', 'balance']

    inlines = [
        TransactionInline,
        HotelInline,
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