# bookings/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q
from .models import Booking, Guest


class GuestFilter(filters.FilterSet):
    """Фильтр/поиск по гостям — для автокомплита при ручном создании брони."""
    search = filters.CharFilter(method='filter_search', label='Поиск')

    class Meta:
        model = Guest
        fields = ['search']

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(first_name__icontains=value) |
            Q(last_name__icontains=value) |
            Q(email__icontains=value) |
            Q(phone__icontains=value)
        )


class BookingFilter(filters.FilterSet):
    """Фильтр для бронирований (API)"""
    status = filters.CharFilter(field_name='status')
    check_in_after = filters.DateFilter(field_name='check_in', lookup_expr='gte')
    check_in_before = filters.DateFilter(field_name='check_in', lookup_expr='lte')
    check_out_after = filters.DateFilter(field_name='check_out', lookup_expr='gte')
    check_out_before = filters.DateFilter(field_name='check_out', lookup_expr='lte')
    # created_at — DateTimeField (в отличие от check_in/check_out), поэтому сравнение
    # через date__gte/date__lte, а не просто gte/lte — иначе lte с датой обрежет по
    # полуночи и исключит брони, созданные позже полуночи в последний день диапазона.
    created_at_after = filters.DateFilter(field_name='created_at', lookup_expr='date__gte')
    created_at_before = filters.DateFilter(field_name='created_at', lookup_expr='date__lte')
    hotel_id = filters.NumberFilter(field_name='unit__hotel__id')
    unit_id = filters.NumberFilter(field_name='unit__id')
    guest_id = filters.NumberFilter(field_name='booking_guests__guest__id')
    owner_id = filters.NumberFilter(method='filter_by_owner', label='Владелец')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    class Meta:
        model = Booking
        fields = [
            'status', 'check_in_after', 'check_in_before',
            'check_out_after', 'check_out_before',
            'created_at_after', 'created_at_before',
            'hotel_id', 'unit_id', 'guest_id'
        ]

    def filter_by_owner(self, queryset, name, value):
        """Фильтр по владельцу (через отель или напрямую для самостоятельной единицы)"""
        return queryset.filter(
            Q(unit__hotel__user_id=value) |
            Q(unit__owner_id=value)
        )

    def filter_search(self, queryset, name, value):
        """Поиск по единице, отелю, гостю"""
        return queryset.filter(
            Q(unit__name__icontains=value) |
            Q(unit__hotel__name__icontains=value) |
            Q(booking_guests__guest__first_name__icontains=value) |
            Q(booking_guests__guest__last_name__icontains=value) |
            Q(booking_guests__guest__email__icontains=value)
        ).distinct()