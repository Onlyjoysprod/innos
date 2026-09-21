# widget/filters.py

from datetime import datetime

from django.utils.translation import gettext_lazy as _
from django_filters import rest_framework as filters
from rest_framework.exceptions import ValidationError

from units.filters_api import UnitFilter
from .models import Widget


class CharInFilter(filters.BaseInFilter, filters.CharFilter):
    pass


class WidgetFilter(filters.FilterSet):
    """Фильтр владельческого CRUD виджетов (GET /api/v1/widget-configs/)."""
    widget_type__in = CharInFilter(field_name='widget_type', lookup_expr='in', label='Типы виджета через запятую')

    class Meta:
        model = Widget
        fields = ['widget_type', 'widget_type__in', 'is_active']


class WidgetUnitFilter(UnitFilter):
    """
    Фильтр публичного списка юнитов виджета (GET /api/widget/{widget_key}/units/).
    Расширяет UnitFilter (общий с владельческим /api/v1/units/) полями
    early_checkin/late_checkout — они специфичны для гостевого бронирования
    через booking_engine (тариф выбирается как get_cheapest_eligible_rate_plan
    выбрал бы его для самой брони), поэтому не добавлены в сам UnitFilter.
    """
    early_checkin = filters.BooleanFilter(
        method='filter_early_checkin',
        label='Доступен ранний заезд на переданные start_date/end_date',
    )
    late_checkout = filters.BooleanFilter(
        method='filter_late_checkout',
        label='Доступен поздний выезд на переданные start_date/end_date',
    )

    def _get_period(self):
        start_date = self.data.get('start_date')
        end_date = self.data.get('end_date')
        if not start_date or not end_date:
            raise ValidationError({'detail': _('early_checkin/late_checkout требуют start_date и end_date')})
        try:
            return (
                datetime.strptime(start_date, '%Y-%m-%d').date(),
                datetime.strptime(end_date, '%Y-%m-%d').date(),
            )
        except ValueError:
            raise ValidationError({'detail': _('start_date/end_date должны быть в формате YYYY-MM-DD')})

    def filter_early_checkin(self, queryset, name, value):
        if not value:
            return queryset
        start_date, end_date = self._get_period()
        from bookings.utils import get_cheapest_eligible_rate_plan, is_early_checkin_allowed
        matching_ids = []
        for unit in queryset:
            rate_plan = get_cheapest_eligible_rate_plan(unit, start_date, end_date, channel='booking_engine')
            if rate_plan and is_early_checkin_allowed(rate_plan, unit, start_date):
                matching_ids.append(unit.id)
        return queryset.filter(id__in=matching_ids)

    def filter_late_checkout(self, queryset, name, value):
        if not value:
            return queryset
        start_date, end_date = self._get_period()
        from bookings.utils import get_cheapest_eligible_rate_plan, is_late_checkout_allowed
        matching_ids = []
        for unit in queryset:
            rate_plan = get_cheapest_eligible_rate_plan(unit, start_date, end_date, channel='booking_engine')
            if rate_plan and is_late_checkout_allowed(rate_plan, unit, end_date):
                matching_ids.append(unit.id)
        return queryset.filter(id__in=matching_ids)
