# payments/filters_api.py

from django_filters import rest_framework as filters
from .models import Payment


class PaymentFilter(filters.FilterSet):
    """Фильтр для платежей (история платежей/подписки на фронте)"""
    payment_type = filters.ChoiceFilter(field_name='payment_type', choices=Payment.PAYMENT_TYPES)
    status = filters.ChoiceFilter(field_name='status', choices=Payment.PAYMENT_STATUS)
    booking_id = filters.NumberFilter(field_name='booking__id')
    booking_number = filters.CharFilter(field_name='booking__booking_number', lookup_expr='icontains')
    tariff_id = filters.NumberFilter(field_name='tariff__id')
    provider_id = filters.NumberFilter(field_name='provider__id')
    created_after = filters.DateTimeFilter(field_name='created_at', lookup_expr='gte')
    created_before = filters.DateTimeFilter(field_name='created_at', lookup_expr='lte')
    paid_after = filters.DateTimeFilter(field_name='paid_at', lookup_expr='gte')
    paid_before = filters.DateTimeFilter(field_name='paid_at', lookup_expr='lte')

    class Meta:
        model = Payment
        fields = [
            'payment_type', 'status', 'booking_id', 'booking_number', 'tariff_id', 'provider_id',
            'created_after', 'created_before', 'paid_after', 'paid_before',
        ]
