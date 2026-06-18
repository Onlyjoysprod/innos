from django.contrib import admin
from .models import Apartment, ApartmentPrice
from services.models import Service
from hotels.filters import ApartmentOwnerFilter, ApartmentPriceOwnerFilter, ApartmentPriceApartmentFilter


class ApartmentPriceInline(admin.TabularInline):
    model = ApartmentPrice
    extra = 1
    fields = ['price', 'start_date', 'end_date', 'is_active']
    show_change_link = True


class ApartmentServiceInline(admin.TabularInline):
    """Услуги, привязанные к апартаментам"""
    model = Service
    extra = 1
    fields = ['name', 'price', 'is_active']
    show_change_link = True

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "apartment":
            # Автоматически подставляем текущие апартаменты
            pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # Фильтруем только услуги, привязанные к апартаментам
        return qs.filter(apartment__isnull=False)


@admin.register(Apartment)
class ApartmentAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'user', 'city', 'country',
        'base_price', 'capacity', 'is_active', 'booking_count', 'created_at'
    ]
    list_filter = ['is_active', 'city', 'country', 'created_at', ApartmentOwnerFilter]
    search_fields = ['name', 'address', 'city', 'country', 'user__username']
    list_display_links = ['id', 'name']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['user']
    # 👇 Добавляем inlines для управления ценами и услугами
    inlines = [ApartmentPriceInline, ApartmentServiceInline]

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'description')
        }),
        ('Адрес', {
            'fields': ('address', 'city', 'country')
        }),
        ('Цена и вместимость', {
            'fields': ('base_price', 'capacity')
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def booking_count(self, obj):
        from bookings.models import Booking
        return Booking.objects.filter(apartment=obj).count()

    booking_count.short_description = 'Бронирований'


@admin.register(ApartmentPrice)
class ApartmentPriceAdmin(admin.ModelAdmin):
    list_display = ['id', 'apartment', 'get_owner', 'price', 'start_date', 'end_date', 'is_active']
    list_filter = [
        'is_active', 'start_date', 'end_date',
        ApartmentPriceOwnerFilter,
        ApartmentPriceApartmentFilter,
    ]
    search_fields = ['apartment__name']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['apartment']
    ordering = ['apartment', 'start_date']

    def get_owner(self, obj):
        return obj.apartment.user.username

    get_owner.short_description = 'Владелец'