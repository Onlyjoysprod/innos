# hotels/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q
from .models import Hotel


class HotelFilter(filters.FilterSet):
    """Фильтр для отелей (API)"""
    city = filters.CharFilter(lookup_expr='iexact', field_name='city')
    country = filters.CharFilter(lookup_expr='iexact', field_name='country')
    is_active = filters.BooleanFilter(field_name='is_active')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    class Meta:
        model = Hotel
        fields = ['city', 'country', 'is_active']

    def filter_search(self, queryset, name, value):
        """Поиск по названию, городу, стране, адресу"""
        return queryset.filter(
            Q(name__icontains=value) |
            Q(city__icontains=value) |
            Q(country__icontains=value) |
            Q(address__icontains=value)
        )
