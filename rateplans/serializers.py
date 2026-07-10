# rateplans/serializers.py

from rest_framework import serializers
from services.models import Service
from .models import RatePlan, RatePlanUnit, RatePlanPeriod


class RatePlanSerializer(serializers.ModelSerializer):
    unit_ids = serializers.SerializerMethodField()

    class Meta:
        model = RatePlan
        fields = [
            'id', 'name',
            'price_mode', 'derived_from', 'price_adjustment_percent', 'price_rounding',
            'min_nights_mode', 'min_nights', 'min_nights_source',
            'included_services',
            'available_front_desk', 'available_booking_engine', 'available_ota',
            'is_active', 'unit_ids', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        owner = user.effective_owner
        instance_id = getattr(self.instance, 'id', None)
        self.fields['derived_from'].queryset = RatePlan.objects.filter(owner=owner).exclude(id=instance_id)
        self.fields['min_nights_source'].queryset = RatePlan.objects.filter(owner=owner).exclude(id=instance_id)
        self.fields['included_services'].child_relation.queryset = Service.objects.filter(user=owner)

    def get_unit_ids(self, obj) -> list:
        return list(obj.rate_plan_units.values_list('unit_id', flat=True))


class RatePlanUnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = RatePlanUnit
        fields = ['id', 'rate_plan', 'unit', 'created_at']
        read_only_fields = ['id', 'created_at']


class RatePlanPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = RatePlanPeriod
        fields = [
            'id', 'rate_plan_unit', 'start_date', 'end_date', 'price',
            'sales_closed', 'checkin_closed', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        owner = user.effective_owner
        self.fields['rate_plan_unit'].queryset = RatePlanUnit.objects.filter(rate_plan__owner=owner)
