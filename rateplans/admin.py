# rateplans/admin.py

from django.contrib import admin
from .models import RatePlan, RatePlanUnit, RatePlanPeriod


class RatePlanPeriodInline(admin.TabularInline):
    model = RatePlanPeriod
    extra = 1
    fields = ['start_date', 'end_date', 'price', 'sales_closed', 'checkin_closed', 'is_active']


class RatePlanUnitInline(admin.TabularInline):
    model = RatePlanUnit
    extra = 1
    fields = ['unit']
    autocomplete_fields = ['unit']
    show_change_link = True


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
    filter_horizontal = ['included_services']
    inlines = [RatePlanUnitInline]


@admin.register(RatePlanUnit)
class RatePlanUnitAdmin(admin.ModelAdmin):
    list_display = ['id', 'rate_plan', 'unit', 'created_at']
    search_fields = ['rate_plan__name', 'unit__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan', 'unit']
    inlines = [RatePlanPeriodInline]


@admin.register(RatePlanPeriod)
class RatePlanPeriodAdmin(admin.ModelAdmin):
    list_display = ['id', 'rate_plan_unit', 'start_date', 'end_date', 'price', 'sales_closed', 'checkin_closed', 'is_active']
    list_filter = ['sales_closed', 'checkin_closed', 'is_active']
    search_fields = ['rate_plan_unit__rate_plan__name', 'rate_plan_unit__unit__name']
    list_display_links = ['id']
    autocomplete_fields = ['rate_plan_unit']
