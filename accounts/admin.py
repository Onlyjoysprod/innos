from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, Tariff, Transaction


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ['user', 'amount', 'transaction_type', 'description', 'created_at']
    list_filter = ['transaction_type', 'created_at']
    search_fields = ['user__username', 'user__email', 'description']
    readonly_fields = ['created_at']
    list_per_page = 20

    def has_change_permission(self, request, obj=None):
        # Запрещаем редактирование транзакций (только просмотр)
        return False

@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = ['name', 'max_hotels', 'max_rooms', 'max_services', 'monthly_price', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name']


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ['username', 'email', 'phone', 'company_name', 'tariff', 'is_active']
    list_filter = ['is_active', 'tariff']
    search_fields = ['username', 'email', 'phone', 'company_name']
    fieldsets = UserAdmin.fieldsets + (
        ('Дополнительная информация', {
            'fields': ('phone', 'avatar', 'company_name', 'tariff'),
        }),
    )