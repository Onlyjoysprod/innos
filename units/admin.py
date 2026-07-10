# units/admin.py

from django.contrib import admin
from uploads.admin import UploadInline
from .filters import UnitHotelFilter, UnitOwnerFilter, UnitPriceOwnerFilter, UnitPriceUnitFilter
from .models import Unit, UnitCategory, UnitPrice, UnitService


class UnitInline(admin.TabularInline):
    model = Unit
    fk_name = 'hotel'
    extra = 1
    fields = ['name', 'category', 'capacity', 'is_active']
    show_change_link = True


class UnitInCategoryInline(admin.TabularInline):
    model = Unit
    fk_name = 'category'
    extra = 0
    fields = ['name', 'hotel', 'capacity', 'is_active']
    readonly_fields = ['hotel']
    show_change_link = True


class UnitPriceInline(admin.TabularInline):
    model = UnitPrice
    extra = 1
    fields = ['price', 'start_date', 'end_date', 'is_active']
    show_change_link = True


class UnitServiceInline(admin.TabularInline):
    model = UnitService
    extra = 1
    fields = ['service', 'is_available']
    autocomplete_fields = ['service']
    show_change_link = True


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'get_parent', 'get_owner', 'category',
        'capacity', 'is_active', 'created_at'
    ]
    list_filter = ['is_active', 'created_at', UnitOwnerFilter, UnitHotelFilter]
    search_fields = ['name', 'description', 'hotel__name', 'owner__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['hotel', 'owner', 'category']
    inlines = [UnitPriceInline, UnitServiceInline, UploadInline]

    def get_parent(self, obj):
        return obj.hotel.name if obj.hotel_id else 'Самостоятельная единица'

    get_parent.short_description = 'Отель'

    def get_owner(self, obj):
        return obj.user.username if obj.user else '-'

    get_owner.short_description = 'Владелец'


@admin.register(UnitCategory)
class UnitCategoryAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'hotel', 'use_shared_media', 'is_active', 'created_at']
    list_filter = ['is_active', 'use_shared_media']
    search_fields = ['name', 'hotel__name']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['hotel']
    inlines = [UnitInCategoryInline, UploadInline]


@admin.register(UnitPrice)
class UnitPriceAdmin(admin.ModelAdmin):
    list_display = ['id', 'unit', 'get_owner', 'price', 'start_date', 'end_date', 'is_active']
    list_filter = ['is_active', 'start_date', 'end_date', UnitPriceOwnerFilter, UnitPriceUnitFilter]
    search_fields = ['unit__name']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['unit']
    ordering = ['unit', 'start_date']

    def get_owner(self, obj):
        return obj.unit.user.username if obj.unit.user else '-'

    get_owner.short_description = 'Владелец'


@admin.register(UnitService)
class UnitServiceAdmin(admin.ModelAdmin):
    list_display = ['id', 'unit', 'service', 'get_owner', 'is_available', 'created_at']
    list_filter = ['is_available', 'created_at']
    search_fields = ['unit__name', 'service__name']
    list_display_links = ['id']
    readonly_fields = ['created_at']
    autocomplete_fields = ['unit', 'service']

    def get_owner(self, obj):
        return obj.unit.user.username if obj.unit.user else '-'

    get_owner.short_description = 'Владелец'
