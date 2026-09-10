# payments/admin.py

from django.contrib import admin
from .models import (
    PaymentProvider, Payment, PlatformCommission,
    TariffDebt, ServiceFeeDebt, DebtSettlement, ServiceFeeDebtMonthlyBonus,
)


@admin.register(PaymentProvider)
class PaymentProviderAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'slug', 'is_active', 'is_default',
        'commission_percent', 'commission_fixed', 'payment_link_ttl_minutes', 'created_at'
    ]
    list_filter = ['is_active', 'is_default']
    search_fields = ['name', 'slug']
    list_display_links = ['name']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Основная информация', {
            'fields': ('name', 'slug', 'handler_class', 'config')
        }),
        ('Комиссия', {
            'fields': ('commission_percent', 'commission_fixed')
        }),
        ('Оплата', {
            'fields': ('payment_link_ttl_minutes',)
        }),
        ('Статус', {
            'fields': ('is_active', 'is_default')
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(PlatformCommission)
class PlatformCommissionAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'commission_percent', 'commission_fixed',
        'charge_service_fee_debt_for_manual_bookings',
        'is_active', 'is_default', 'created_at'
    ]
    list_filter = ['is_active', 'is_default', 'created_at']
    search_fields = ['name', 'description']
    list_display_links = ['name']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Основная информация', {
            'fields': ('name', 'description')
        }),
        ('Комиссия', {
            'fields': ('commission_percent', 'commission_fixed')
        }),
        ('Статус', {
            'fields': ('is_active', 'is_default', 'charge_service_fee_debt_for_manual_bookings')
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(TariffDebt)
class TariffDebtAdmin(admin.ModelAdmin):
    list_display = ['reference', 'owner', 'tariff', 'addon', 'amount', 'month', 'accrued_at', 'settlement']
    list_filter = ['month']
    search_fields = ['owner__username', 'id']
    readonly_fields = ['accrued_at']
    autocomplete_fields = ['owner', 'tariff', 'addon']

    def reference(self, obj):
        return obj.reference


@admin.register(ServiceFeeDebt)
class ServiceFeeDebtAdmin(admin.ModelAdmin):
    list_display = ['reference', 'owner', 'booking', 'amount', 'month', 'is_reversed', 'accrued_at', 'settlement']
    list_filter = ['month', 'is_reversed']
    search_fields = ['owner__username', 'id']
    readonly_fields = ['accrued_at']
    autocomplete_fields = ['owner', 'booking']

    def reference(self, obj):
        return obj.reference


@admin.register(DebtSettlement)
class DebtSettlementAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'owner', 'tariff_debt_amount', 'service_fee_debt_amount',
        'bonus_amount', 'from_balance_amount', 'settled_via', 'settled_by', 'created_at',
    ]
    list_filter = ['settled_via', 'created_at']
    search_fields = ['owner__username']
    readonly_fields = ['created_at']
    autocomplete_fields = ['owner', 'payment', 'settled_by']


@admin.register(ServiceFeeDebtMonthlyBonus)
class ServiceFeeDebtMonthlyBonusAdmin(admin.ModelAdmin):
    list_display = ['owner', 'month', 'amount', 'settlement', 'created_at']
    search_fields = ['owner__username']
    readonly_fields = ['created_at']
    autocomplete_fields = ['owner']


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'user', 'booking', 'amount', 'commission',
        'amount_after_commission', 'payment_type', 'status', 'created_at'
    ]
    list_filter = ['payment_type', 'status', 'created_at', 'provider']
    search_fields = ['user__username', 'user__email', 'external_id', 'customer_email']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at', 'paid_at', 'commission', 'amount_after_commission']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'booking', 'provider', 'payment_type', 'status')
        }),
        ('Финансы', {
            'fields': ('amount', 'commission', 'amount_after_commission')
        }),
        ('Внешние данные', {
            'fields': ('external_id', 'external_status', 'payment_url', 'payment_token')
        }),
        ('Данные плательщика', {
            'fields': ('customer_email', 'customer_name', 'customer_phone')
        }),
        ('Дополнительно', {
            'fields': ('metadata', 'paid_at')
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    actions = ['mark_as_paid']

    def mark_as_paid(self, request, queryset):
        for payment in queryset:
            if payment.status == 'created':
                payment.calculate_commission()  # Пересчитываем комиссию
                payment.mark_as_paid()
        self.message_user(request, f'{queryset.count()} платежей отмечены как оплаченные.')

    mark_as_paid.short_description = 'Отметить выбранные платежи как оплаченные'