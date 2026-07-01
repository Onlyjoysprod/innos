# apartments/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q, OuterRef, Subquery, Exists
from .models import Apartment, ApartmentPrice
from bookings.models import Booking


class ApartmentFilter(filters.FilterSet):
    """Фильтр для апартаментов (API)"""
    city = filters.CharFilter(lookup_expr='icontains', field_name='city')
    country = filters.CharFilter(lookup_expr='icontains', field_name='country')
    is_active = filters.BooleanFilter(field_name='is_active')
    capacity = filters.NumberFilter(field_name='capacity', lookup_expr='gte')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    # Фильтры по ценам
    min_price = filters.NumberFilter(method='filter_min_price', label='Минимальная цена')
    max_price = filters.NumberFilter(method='filter_max_price', label='Максимальная цена')

    # Фильтры по датам
    start_date = filters.DateFilter(method='filter_available', label='Дата заезда')
    end_date = filters.DateFilter(method='filter_available', label='Дата выезда')

    class Meta:
        model = Apartment
        fields = ['city', 'country', 'is_active', 'capacity']

    def filter_available(self, queryset, name, value):
        start_date = self.data.get('start_date')
        end_date = self.data.get('end_date')
        if not start_date or not end_date:
            return queryset

        overlapping_bookings = Booking.objects.filter(
            apartment=OuterRef('pk'),
            status__in=['pending', 'confirmed', 'completed'],
            check_in__lt=end_date,
            check_out__gt=start_date
        )

        return queryset.filter(~Exists(overlapping_bookings))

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