# apartments/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q, OuterRef, Subquery
from .models import Apartment, ApartmentPrice


class ApartmentFilter(filters.FilterSet):
    """Фильтр для апартаментов (API)"""
    city = filters.CharFilter(lookup_expr='icontains', field_name='city')
    country = filters.CharFilter(lookup_expr='icontains', field_name='country')
    is_active = filters.BooleanFilter(field_name='is_active')
    capacity = filters.NumberFilter(field_name='capacity', lookup_expr='gte')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    min_price = filters.NumberFilter(method='filter_min_price', label='Минимальная цена')
    max_price = filters.NumberFilter(method='filter_max_price', label='Максимальная цена')

    class Meta:
        model = Apartment
        fields = ['city', 'country', 'is_active', 'capacity']

    def filter_search(self, queryset, name, value):
        """Поиск по названию, городу, стране, адресу"""
        return queryset.filter(
            Q(name__icontains=value) |
            Q(city__icontains=value) |
            Q(country__icontains=value) |
            Q(address__icontains=value)
        )

    def filter_min_price(self, queryset, name, value):
        """Фильтр по минимальной цене (через ApartmentPrice)"""
        apt_ids = ApartmentPrice.objects.filter(
            apartment=OuterRef('pk'),
            is_active=True,
            price__gte=value
        ).values('apartment_id').distinct()

        return queryset.filter(id__in=Subquery(apt_ids))

    def filter_max_price(self, queryset, name, value):
        """Фильтр по максимальной цене (через ApartmentPrice)"""
        apt_ids = ApartmentPrice.objects.filter(
            apartment=OuterRef('pk'),
            is_active=True,
            price__lte=value
        ).values('apartment_id').distinct()

        return queryset.filter(id__in=Subquery(apt_ids))