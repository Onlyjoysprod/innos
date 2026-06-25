# bookings/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q
from .models import Booking


class BookingFilter(filters.FilterSet):
    """Фильтр для бронирований (API)"""
    status = filters.CharFilter(field_name='status')
    check_in_after = filters.DateFilter(field_name='check_in', lookup_expr='gte')
    check_in_before = filters.DateFilter(field_name='check_in', lookup_expr='lte')
    check_out_after = filters.DateFilter(field_name='check_out', lookup_expr='gte')
    check_out_before = filters.DateFilter(field_name='check_out', lookup_expr='lte')
    hotel_id = filters.NumberFilter(field_name='room__hotel__id')
    apartment_id = filters.NumberFilter(field_name='apartment__id')
    room_id = filters.NumberFilter(field_name='room__id')
    guest_id = filters.NumberFilter(field_name='guest__id')
    owner_id = filters.NumberFilter(method='filter_by_owner', label='Владелец')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    class Meta:
        model = Booking
        fields = [
            'status', 'check_in_after', 'check_in_before',
            'check_out_after', 'check_out_before',
            'hotel_id', 'apartment_id', 'room_id', 'guest_id'
        ]

    def filter_by_owner(self, queryset, name, value):
        """Фильтр по владельцу (через отель или апартаменты)"""
        return queryset.filter(
            Q(room__hotel__user_id=value) |
            Q(apartment__user_id=value)
        )

    def filter_search(self, queryset, name, value):
        """Поиск по номеру, отелю, апартаментам, гостю"""
        return queryset.filter(
            Q(room__name__icontains=value) |
            Q(room__hotel__name__icontains=value) |
            Q(apartment__name__icontains=value) |
            Q(guest__first_name__icontains=value) |
            Q(guest__last_name__icontains=value) |
            Q(guest__email__icontains=value)
        )