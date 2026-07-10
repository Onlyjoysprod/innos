# widget/serializers.py
"""
Публичные (гостевые) сериализаторы — без авторизации, поэтому никаких
внутренних/чувствительных полей (владелец, юр./фискальные данные и т.п.).
"""

from datetime import datetime

from rest_framework import serializers

from bookings.models import Booking
from hotels.models import Hotel
from units.models import Unit


class WidgetHotelSerializer(serializers.ModelSerializer):
    logo_url = serializers.ReadOnlyField()
    main_image = serializers.SerializerMethodField()

    class Meta:
        model = Hotel
        fields = [
            'id', 'name', 'description', 'property_type', 'star_rating', 'website',
            'timezone', 'currency', 'language', 'check_in_time', 'check_out_time',
            'phone', 'email', 'country', 'postal_code', 'city', 'address',
            'city_latin', 'address_latin', 'latitude', 'longitude',
            'logo_url', 'main_image',
        ]

    def get_main_image(self, obj) -> str | None:
        main_media = obj.uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return main_media.file.url
        first_image = obj.uploads.filter(media_type='image').first()
        return first_image.file.url if first_image and first_image.file else None


class WidgetUnitSerializer(serializers.ModelSerializer):
    """
    effective — значения общих полей с учётом наследования от отеля (для
    единиц отеля) или собственные значения (для самостоятельных единиц) —
    то же самое, что и в UnitSerializer для владельца, только без
    служебных write-полей.
    """
    main_image = serializers.SerializerMethodField()
    media_count = serializers.SerializerMethodField()
    effective = serializers.SerializerMethodField()
    price_for_period = serializers.SerializerMethodField(
        help_text='Сумма за период — только если в запросе переданы start_date и end_date'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'category', 'name', 'description', 'capacity', 'area', 'floor',
            'effective', 'main_image', 'media_count', 'price_for_period',
        ]

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_main_image(self, obj) -> str | None:
        uploads = obj.get_effective_uploads()
        main_media = uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return main_media.file.url
        first_image = uploads.filter(media_type='image').first()
        return first_image.file.url if first_image and first_image.file else None

    def get_media_count(self, obj) -> int:
        return obj.get_effective_uploads().count()

    def get_price_for_period(self, obj) -> str | None:
        request = self.context.get('request')
        if not request:
            return None
        start = request.query_params.get('start_date')
        end = request.query_params.get('end_date')
        if not start or not end:
            return None
        try:
            start_date = datetime.strptime(start, '%Y-%m-%d').date()
            end_date = datetime.strptime(end, '%Y-%m-%d').date()
        except ValueError:
            return None
        if start_date >= end_date:
            return None
        from bookings.utils import get_eligible_rate_plans, calculate_price_for_period
        eligible = get_eligible_rate_plans(obj, start_date, end_date, channel='booking_engine')
        if not eligible:
            return None
        cheapest = min(eligible, key=lambda rp: calculate_price_for_period(rp, obj, start_date, end_date))
        return str(calculate_price_for_period(cheapest, obj, start_date, end_date))


class WidgetBookingCreateSerializer(serializers.Serializer):
    """Бронирование гостем без авторизации — контакты вместо guest_ids."""
    unit = serializers.PrimaryKeyRelatedField(queryset=Unit.objects.none())
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    guests_count = serializers.IntegerField(min_value=1, default=1)
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=20)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        owner = self.context.get('owner')
        if owner:
            from django.db.models import Q
            self.fields['unit'].queryset = Unit.objects.filter(
                Q(hotel__user=owner) | Q(owner=owner), is_active=True
            )

    def validate(self, data):
        unit = data['unit']
        check_in = data['check_in']
        check_out = data['check_out']

        if check_in >= check_out:
            raise serializers.ValidationError('Дата выезда должна быть позже даты заезда')

        from bookings.utils import is_available_for_dates, get_eligible_rate_plans, calculate_price_for_period
        if not is_available_for_dates(unit, check_in, check_out):
            raise serializers.ValidationError(f'"{unit.name}" занята на выбранные даты')

        # Виджет — публичный "модуль бронирования": выбираем самый дешёвый
        # из тарифов, у которых available_booking_engine=True и которые
        # покрывают весь период без пробелов в цене.
        eligible = get_eligible_rate_plans(unit, check_in, check_out, channel='booking_engine')
        if not eligible:
            raise serializers.ValidationError(f'"{unit.name}" не продаётся на выбранные даты')
        self._resolved_rate_plan = min(
            eligible, key=lambda rp: calculate_price_for_period(rp, unit, check_in, check_out)
        )

        return data

    def create(self, validated_data):
        import uuid
        from bookings.models import Guest, BookingGuest
        from bookings.notifications import notify_guest_booking_created
        from bookings.utils import calculate_price_for_period

        owner = self.context['owner']
        unit = validated_data['unit']
        rate_plan = self._resolved_rate_plan

        guest = Guest.objects.create(
            created_by=owner,
            first_name=validated_data['first_name'],
            last_name=validated_data['last_name'],
            email=validated_data['email'],
            phone=validated_data['phone'],
        )
        total_price = calculate_price_for_period(
            rate_plan, unit, validated_data['check_in'], validated_data['check_out']
        )
        booking = Booking.objects.create(
            unit=unit,
            rate_plan=rate_plan,
            check_in=validated_data['check_in'],
            check_out=validated_data['check_out'],
            guests_count=validated_data['guests_count'],
            total_price=total_price,
            source='widget',
            status='pending',
            guest_access_token=uuid.uuid4(),
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        notify_guest_booking_created(booking)
        return booking


class WidgetBookingResultSerializer(serializers.ModelSerializer):
    """Что видит гость по своей брони (по guest_access_token)."""
    unit_name = serializers.CharField(source='unit.name', read_only=True)

    class Meta:
        model = Booking
        fields = [
            'id', 'guest_access_token', 'unit_name', 'check_in', 'check_out',
            'guests_count', 'total_price', 'status', 'created_at'
        ]
