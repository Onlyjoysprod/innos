# bookings/filters.py — фильтры для Django admin

from django.contrib.admin import SimpleListFilter
from django.contrib.auth import get_user_model
from django.db import models
from units.models import Unit

User = get_user_model()


class BookingOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для бронирований (через отель или самостоятельную единицу)"""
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
                models.Q(unit__hotel__user_id=self.value()) |
                models.Q(unit__owner_id=self.value())
            )
        return queryset


class BookingUnitFilter(SimpleListFilter):
    """Фильтр по бронируемой единице"""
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
