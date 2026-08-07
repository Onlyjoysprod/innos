# units/filters_api.py

from django_filters import rest_framework as filters
from django.db.models import Q, F, OuterRef, Subquery, Exists
from .models import Unit
from rateplans.models import RatePlanPeriod
from bookings.models import Booking


class NumberInFilter(filters.BaseInFilter, filters.NumberFilter):
    pass


class UnitFilter(filters.FilterSet):
    """Фильтр для бронируемых единиц (API)"""
    hotel_id = filters.NumberFilter(field_name='hotel__id')
    owner_id = filters.NumberFilter(method='filter_owner', label='Владелец')
    category_id = filters.NumberFilter(field_name='category__id')
    id__in = NumberInFilter(field_name='id', lookup_expr='in', label='Список ID через запятую')
    capacity = filters.NumberFilter(
        method='filter_capacity', label='Вместимость (взрослые + дети)',
        help_text='Общая вместимость (adult_capacity + child_capacity) не меньше указанной'
    )
    is_active = filters.BooleanFilter(field_name='is_active')
    search = filters.CharFilter(method='filter_search', label='Поиск')

    min_price = filters.NumberFilter(method='filter_min_price', label='Минимальная цена')
    max_price = filters.NumberFilter(method='filter_max_price', label='Максимальная цена')

    start_date = filters.DateFilter(method='filter_available', label='Дата заезда')
    end_date = filters.DateFilter(method='filter_available', label='Дата выезда')

    class Meta:
        model = Unit
        fields = ['hotel_id', 'owner_id', 'category_id', 'id__in', 'min_price', 'max_price', 'capacity', 'is_active']

    def filter_capacity(self, queryset, name, value):
        return queryset.annotate(
            _total_capacity=F('adult_capacity') + F('child_capacity')
        ).filter(_total_capacity__gte=value)

    def filter_owner(self, queryset, name, value):
        """Владелец — либо через отель, либо напрямую (самостоятельная единица)"""
        return queryset.filter(Q(hotel__user_id=value) | Q(owner_id=value))

    def filter_search(self, queryset, name, value):
        return queryset.filter(Q(name__icontains=value) | Q(description__icontains=value))

    def filter_min_price(self, queryset, name, value):
        unit_ids = RatePlanPeriod.objects.filter(
            rate_plan_unit__unit=OuterRef('pk'), is_active=True, price__gte=value
        ).values('rate_plan_unit__unit_id').distinct()
        return queryset.filter(id__in=Subquery(unit_ids))

    def filter_max_price(self, queryset, name, value):
        unit_ids = RatePlanPeriod.objects.filter(
            rate_plan_unit__unit=OuterRef('pk'), is_active=True, price__lte=value
        ).values('rate_plan_unit__unit_id').distinct()
        return queryset.filter(id__in=Subquery(unit_ids))

    def filter_available(self, queryset, name, value):
        """
        Занятость единицы на [start_date, end_date) — то же условие, что и
        bookings.utils.is_available_for_dates (обычное пересечение ночей +
        одобренные выходы за стандартный час на граничный день,
        requested_late_checkout/requested_early_checkin соседней брони), не
        просто наивное пересечение интервалов дат. Юнит не должен попадать в
        результаты поиска, если реальную бронь на эти даты сервер бы
        отклонил из-за такого конфликта.
        """
        start_date = self.data.get('start_date')
        end_date = self.data.get('end_date')
        if not start_date or not end_date:
            return queryset

        overlapping_bookings = Booking.objects.filter(
            unit=OuterRef('pk'),
            status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
        ).filter(
            Q(check_in__lt=end_date, check_out__gt=start_date) |
            Q(check_out=start_date, requested_late_checkout=True) |
            Q(check_in=end_date, requested_early_checkin=True)
        )
        return queryset.filter(~Exists(overlapping_bookings))
