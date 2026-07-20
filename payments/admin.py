# payments/admin.py

from django.contrib import admin
from .models import PaymentProvider, Payment, PlatformCommission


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
        'apply_to_manual_bookings', 'is_active', 'is_default', 'created_at'
    ]
    list_filter = ['is_active', 'is_default', 'apply_to_manual_bookings', 'created_at']
    search_fields = ['name', 'description']
    list_display_links = ['name']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Основная информация', {
            'fields': ('name', 'description')
        }),
        ('Комиссия', {
            'fields': ('commission_percent', 'commission_fixed', 'apply_to_manual_bookings')
        }),
        ('Статус', {
            'fields': ('is_active', 'is_default')
        }),
        ('Системная информация', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'user', 'booking', 'amount', 'commission',
        'amount_after_commission', 'payment_type', 'status', 'created_at'
    ]
    list_filter = ['payment_type', 'status', 'created_at', 'provider']
    search_fields = ['user__username', 'user__email', 'external_id', 'customer_email']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at', 'paid_at', 'commission', 'amount_after_commission',
                       'applied_commission']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'booking', 'provider', 'payment_type', 'status')
        }),
        ('Финансы', {
            'fields': ('amount', 'commission', 'amount_after_commission', 'applied_commission')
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