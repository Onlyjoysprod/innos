# hotels/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q, OuterRef, Subquery, Exists
from .models import Hotel, Room, RoomPrice
from bookings.models import Booking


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


class RoomFilter(filters.FilterSet):
    """Фильтр для номеров (API)"""
    hotel_id = filters.NumberFilter(field_name='hotel__id')
    hotel__user_id = filters.NumberFilter(field_name='hotel__user__id')
    # min_price = filters.NumberFilter(field_name='base_price', lookup_expr='gte')
    # max_price = filters.NumberFilter(field_name='base_price', lookup_expr='lte')
    capacity = filters.NumberFilter(field_name='capacity', lookup_expr='gte')
    is_available = filters.BooleanFilter(field_name='is_available')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    # Фильтр по минимальной цене (через RoomPrice)
    min_price = filters.NumberFilter(method='filter_min_price', label='Минимальная цена')
    max_price = filters.NumberFilter(method='filter_max_price', label='Максимальная цена')

    # Фильтры по датам
    start_date = filters.DateFilter(method='filter_available', label='Дата заезда')
    end_date = filters.DateFilter(method='filter_available', label='Дата выезда')

    def filter_available(self, queryset, name, value):
        start_date = self.data.get('start_date')
        end_date = self.data.get('end_date')
        if not start_date or not end_date:
            return queryset

        overlapping_bookings = Booking.objects.filter(
            room=OuterRef('pk'),
            status__in=['pending', 'confirmed', 'completed'],
            check_in__lt=end_date,
            check_out__gt=start_date
        )
        return queryset.filter(~Exists(overlapping_bookings))

    class Meta:
        model = Room
        fields = ['hotel_id', 'hotel__user_id', 'min_price', 'max_price', 'capacity', 'is_available']

    def filter_search(self, queryset, name, value):
        """Поиск по названию и описанию"""
        return queryset.filter(
            Q(name__icontains=value) |
            Q(description__icontains=value)
        )

    def filter_min_price(self, queryset, name, value):
        """Фильтр по минимальной цене (через RoomPrice)"""
        # Находим номера, у которых есть активная цена >= value
        room_ids = RoomPrice.objects.filter(
            room=OuterRef('pk'),
            is_active=True,
            price__gte=value
        ).values('room_id').distinct()

        return queryset.filter(id__in=Subquery(room_ids))

    def filter_max_price(self, queryset, name, value):
        """Фильтр по максимальной цене (через RoomPrice)"""
        room_ids = RoomPrice.objects.filter(
            room=OuterRef('pk'),
            is_active=True,
            price__lte=value
        ).values('room_id').distinct()

        return queryset.filter(id__in=Subquery(room_ids))
