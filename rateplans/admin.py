# rateplans/admin.py

from django.contrib import admin
from .models import RatePlan, RatePlanUnit, RatePlanPeriod, RatePlanRestriction, RatePlanCancellationPeriod


class RatePlanPeriodInline(admin.TabularInline):
    model = RatePlanPeriod
    extra = 1
    fields = ['start_date', 'end_date', 'price', 'is_active']


class RatePlanRestrictionInline(admin.TabularInline):
    model = RatePlanRestriction
    extra = 0
    fields = [
        'start_date', 'end_date', 'sales_closed', 'checkin_closed',
        'early_checkin_allowed', 'late_checkout_allowed', 'is_active',
    ]


class RatePlanUnitInline(admin.TabularInline):
    model = RatePlanUnit
    extra = 1
    fields = ['unit']
    autocomplete_fields = ['unit']
    show_change_link = True


class RatePlanCancellationPeriodInline(admin.TabularInline):
    model = RatePlanCancellationPeriod
    extra = 0
    fields = ['start_date', 'end_date', 'free_cancellation_days_before']


@admin.register(RatePlan)
class RatePlanAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'owner', 'price_mode', 'min_nights_mode',
        'available_front_desk', 'available_booking_engine', 'available_ota', 'is_active',
    ]
    list_filter = ['price_mode', 'min_nights_mode', 'is_active', 'available_front_desk', 'available_booking_engine', 'available_ota']
    search_fields = ['name', 'owner__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['owner', 'derived_from', 'min_nights_source']
    filter_horizontal = ['included_services', 'allowed_managers']
    inlines = [RatePlanUnitInline, RatePlanCancellationPeriodInline]
    fieldsets = (
        ('Основное', {
            'fields': ('owner', 'name', 'is_active', 'available_front_desk', 'available_booking_engine', 'available_ota')
        }),
        ('Цена', {
            'fields': ('price_mode', 'derived_from', 'price_adjustment_percent', 'price_rounding')
        }),
        ('Ограничения', {
            'fields': (
                'min_nights_mode', 'min_nights', 'min_nights_source',
                'min_guests', 'max_guests', 'included_services',
            )
        }),
        ('Ранний заезд / поздний выезд', {
            'fields': (
                'early_checkin_enabled', 'early_checkin_mode', 'early_checkin_percent', 'early_checkin_fixed_amount',
                'late_checkout_enabled', 'late_checkout_mode', 'late_checkout_percent', 'late_checkout_fixed_amount',
            )
        }),
        ('Доступ менеджеров', {
            'fields': ('restrict_to_managers', 'allowed_managers')
        }),
        ('Правила аннуляции', {
            'fields': (
                'free_cancellation_days_before', 'cancellation_penalty_type',
                'cancellation_penalty_percent', 'cancellation_penalty_amount', 'cancellation_comment',
            )
        }),
        ('Гарантия бронирования', {
            'fields': (
                'guarantee_type', 'guarantee_prepayment_type', 'guarantee_prepayment_percent_base',
                'guarantee_prepayment_percent', 'guarantee_prepayment_fixed_amount',
            )
        }),
        ('Релиз-период', {
            'fields': (
                'release_open_days_before', 'release_open_hours_before',
                'release_close_days_before', 'release_close_hours_before',
            )
        }),
        ('Служебное', {'fields': ('created_at', 'updated_at')}),
    )


@admin.register(RatePlanUnit)
class RatePlanUnitAdmin(admin.ModelAdmin):
    list_display = ['id', 'rate_plan', 'unit', 'created_at']
    search_fields = ['rate_plan__name', 'unit__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan', 'unit']
    inlines = [RatePlanPeriodInline, RatePlanRestrictionInline]


@admin.register(RatePlanPeriod)
class RatePlanPeriodAdmin(admin.ModelAdmin):
    list_display = ['id', 'rate_plan_unit', 'start_date', 'end_date', 'price', 'is_active']
    list_filter = ['is_active']
    search_fields = ['rate_plan_unit__rate_plan__name', 'rate_plan_unit__unit__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan_unit']


@admin.register(RatePlanRestriction)
class RatePlanRestrictionAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'rate_plan_unit', 'start_date', 'end_date', 'sales_closed', 'checkin_closed',
        'early_checkin_allowed', 'late_checkout_allowed', 'is_active',
    ]
    list_filter = ['sales_closed', 'checkin_closed', 'early_checkin_allowed', 'late_checkout_allowed', 'is_active']
    search_fields = ['rate_plan_unit__rate_plan__name', 'rate_plan_unit__unit__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan_unit']


@admin.register(RatePlanCancellationPeriod)
class RatePlanCancellationPeriodAdmin(admin.ModelAdmin):
    list_display = ['id', 'rate_plan', 'start_date', 'end_date', 'free_cancellation_days_before']
    search_fields = ['rate_plan__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan']
