# hotels/filters.py — фильтры для Django admin

from django.contrib.admin import SimpleListFilter
from django.contrib.auth import get_user_model

User = get_user_model()


class HotelOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу отеля"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(user_id=self.value())
        return queryset
