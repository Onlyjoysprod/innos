# units/filters.py — фильтры для Django admin

from django.contrib.admin import SimpleListFilter
from django.contrib.auth import get_user_model
from django.db import models
from hotels.models import Hotel
from .models import Unit

User = get_user_model()


class UnitOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для единиц (через отель или напрямую)"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(
            models.Q(hotels__isnull=False) | models.Q(standalone_units__isnull=False)
        ).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                models.Q(hotel__user_id=self.value()) | models.Q(owner_id=self.value())
            )
        return queryset


class UnitHotelFilter(SimpleListFilter):
    """Фильтр по отелю для единиц"""
    title = 'Отель'
    parameter_name = 'hotel'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)
        hotels = Hotel.objects.all()
        if owner_id:
            hotels = hotels.filter(user_id=owner_id)
        return [(hotel.id, hotel.name) for hotel in hotels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(hotel_id=self.value())
        return queryset


class UnitPriceOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для цен единиц"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(
            models.Q(hotels__isnull=False) | models.Q(standalone_units__isnull=False)
        ).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                models.Q(unit__hotel__user_id=self.value()) | models.Q(unit__owner_id=self.value())
            )
        return queryset


class UnitPriceUnitFilter(SimpleListFilter):
    """Фильтр по единице для цен единиц"""
    title = 'Единица'
    parameter_name = 'unit'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)
        units = Unit.objects.all()
        if owner_id:
            units = units.filter(models.Q(hotel__user_id=owner_id) | models.Q(owner_id=owner_id))
        return [(unit.id, unit.name) for unit in units]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(unit_id=self.value())
        return queryset
