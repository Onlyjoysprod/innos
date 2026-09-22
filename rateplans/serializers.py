# rateplans/serializers.py

from rest_framework import serializers
from core.permissions import get_effective_owner
from services.models import Service
from .models import (
    RatePlan, RatePlanUnit, RatePlanPeriod, RatePlanRestriction, RatePlanCancellationPeriod,
    set_price_period,
)


class RatePlanCancellationPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = RatePlanCancellationPeriod
        fields = ['id', 'rate_plan', 'start_date', 'end_date', 'free_cancellation_days_before', 'created_at']
        read_only_fields = ['id', 'created_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        self.fields['rate_plan'].queryset = RatePlan.objects.filter(owner=owner)


class RatePlanSerializer(serializers.ModelSerializer):
    unit_ids = serializers.SerializerMethodField()
    initial_unit_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True,
        help_text='Только при создании тарифа — сразу подключить тариф к перечисленным юнитам '
                   '(эквивалент серии вызовов attach_unit сразу после создания). На обновлении '
                   'игнорируется — используйте attach_unit/attach_category/attach_hotel/detach_unit.',
    )
    currency = serializers.SerializerMethodField(
        help_text='Валюта денежных полей тарифа (early_checkin_fixed_amount, late_checkout_fixed_amount, '
                   'cancellation_penalty_amount и т.д.) — accounts.User.currency владельца тарифа'
    )

    class Meta:
        model = RatePlan
        fields = [
            'id', 'name',
            'price_mode', 'derived_from', 'price_adjustment_percent', 'price_rounding', 'pricing_mode',
            'min_nights_mode', 'min_nights', 'min_nights_source', 'min_guests', 'max_guests',
            'included_services',
            'early_checkin_enabled', 'early_checkin_mode', 'early_checkin_percent', 'early_checkin_fixed_amount',
            'late_checkout_enabled', 'late_checkout_mode', 'late_checkout_percent', 'late_checkout_fixed_amount',
            'free_cancellation_days_before', 'cancellation_penalty_type',
            'cancellation_penalty_percent', 'cancellation_penalty_amount', 'cancellation_comment',
            'guarantee_type', 'guarantee_prepayment_type', 'guarantee_prepayment_percent_base',
            'guarantee_prepayment_percent', 'guarantee_prepayment_fixed_amount',
            'release_open_days_before', 'release_open_hours_before',
            'release_close_days_before', 'release_close_hours_before',
            'available_front_desk', 'available_booking_engine', 'available_ota',
            'use_child_pricing',
            'restrict_to_managers', 'allowed_managers',
            'is_active', 'unit_ids', 'initial_unit_ids', 'currency', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        instance_id = getattr(self.instance, 'id', None)
        self.fields['derived_from'].queryset = RatePlan.objects.filter(owner=owner).exclude(id=instance_id)
        self.fields['min_nights_source'].queryset = RatePlan.objects.filter(owner=owner).exclude(id=instance_id)
        self.fields['included_services'].child_relation.queryset = Service.objects.filter(user=owner)
        from accounts.models import User
        self.fields['allowed_managers'].child_relation.queryset = User.objects.filter(
            account_owner=owner, role='manager'
        )

    def validate_initial_unit_ids(self, value):
        # Поле осмысленно только на создании (см. RatePlanViewSet.perform_create)
        # — на update молча проигнорировать было бы легко перепутать с
        # attach_unit, поэтому явная ошибка вместо тихого no-op.
        if self.instance is not None and value:
            raise serializers.ValidationError(
                'initial_unit_ids доступно только при создании тарифа — для уже существующего '
                'используйте attach_unit/attach_category/attach_hotel'
            )
        return value

    def get_unit_ids(self, obj) -> list[int]:
        return list(obj.rate_plan_units.values_list('unit_id', flat=True))

    def get_currency(self, obj) -> str:
        return obj.owner.currency


class RatePlanUnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = RatePlanUnit
        fields = ['id', 'rate_plan', 'unit', 'created_at']
        read_only_fields = ['id', 'created_at']


class RatePlanPeriodSerializer(serializers.ModelSerializer):
    currency = serializers.SerializerMethodField(
        help_text='Валюта price/child_price — accounts.User.currency владельца тарифа'
    )

    class Meta:
        model = RatePlanPeriod
        fields = [
            'id', 'rate_plan_unit', 'start_date', 'end_date', 'price', 'child_price', 'currency',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        self.fields['rate_plan_unit'].queryset = RatePlanUnit.objects.filter(rate_plan__owner=owner)

    def get_currency(self, obj) -> str:
        return obj.rate_plan_unit.rate_plan.owner.currency

    def create(self, validated_data):
        return set_price_period(
            validated_data['rate_plan_unit'], validated_data['start_date'], validated_data['end_date'],
            price=validated_data.get('price'), child_price=validated_data.get('child_price'),
        )

    def update(self, instance, validated_data):
        # PATCH/PUT напрямую через instance.save() обошли бы set_price_period()
        # и могли бы оставить пересекающиеся диапазоны в базе — вместо этого
        # убираем старую строку и заново прогоняем новые границы через
        # set_price_period(), которая разрешает пересечения с остальными строками.
        rate_plan_unit = validated_data.get('rate_plan_unit', instance.rate_plan_unit)
        start_date = validated_data.get('start_date', instance.start_date)
        end_date = validated_data.get('end_date', instance.end_date)
        price = validated_data.get('price', instance.price)
        child_price = validated_data.get('child_price', instance.child_price)
        instance.delete()
        return set_price_period(rate_plan_unit, start_date, end_date, price=price, child_price=child_price)


class RatePlanRestrictionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RatePlanRestriction
        fields = [
            'id', 'rate_plan_unit', 'start_date', 'end_date',
            'sales_closed', 'checkin_closed', 'early_checkin_allowed', 'late_checkout_allowed',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        self.fields['rate_plan_unit'].queryset = RatePlanUnit.objects.filter(rate_plan__owner=owner)

    def create(self, validated_data):
        from .models import set_restriction
        return set_restriction(
            validated_data['rate_plan_unit'], validated_data['start_date'], validated_data['end_date'],
            sales_closed=validated_data.get('sales_closed', False),
            checkin_closed=validated_data.get('checkin_closed', False),
            early_checkin_allowed=validated_data.get('early_checkin_allowed', False),
            late_checkout_allowed=validated_data.get('late_checkout_allowed', False),
        )

    def update(self, instance, validated_data):
        # Как и у RatePlanPeriodSerializer — PATCH/PUT напрямую обошли бы
        # set_restriction() и могли бы оставить пересекающиеся диапазоны.
        from .models import set_restriction
        rate_plan_unit = validated_data.get('rate_plan_unit', instance.rate_plan_unit)
        start_date = validated_data.get('start_date', instance.start_date)
        end_date = validated_data.get('end_date', instance.end_date)
        sales_closed = validated_data.get('sales_closed', instance.sales_closed)
        checkin_closed = validated_data.get('checkin_closed', instance.checkin_closed)
        early_checkin_allowed = validated_data.get('early_checkin_allowed', instance.early_checkin_allowed)
        late_checkout_allowed = validated_data.get('late_checkout_allowed', instance.late_checkout_allowed)
        instance.delete()
        return set_restriction(
            rate_plan_unit, start_date, end_date,
            sales_closed=sales_closed, checkin_closed=checkin_closed,
            early_checkin_allowed=early_checkin_allowed, late_checkout_allowed=late_checkout_allowed,
        )
