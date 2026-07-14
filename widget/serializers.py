# widget/serializers.py
"""
Публичные (гостевые) сериализаторы — без авторизации, поэтому никаких
внутренних/чувствительных полей (владелец, юр./фискальные данные и т.п.).
"""

from datetime import datetime

from rest_framework import serializers

from core.utils import absolute_media_url
from bookings.models import Booking
from hotels.models import Hotel
from units.models import Unit
from services.models import Service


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
            return absolute_media_url(main_media.file)
        first_image = obj.uploads.filter(media_type='image').first()
        return absolute_media_url(first_image.file) if first_image and first_image.file else None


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
    services = serializers.SerializerMethodField(
        help_text='Включённые (бесплатные/по тарифу) и дополнительные (платные) услуги. '
                   'Тариф для "включённых" определяется по start_date/end_date, если переданы.'
    )
    checkin_options = serializers.SerializerMethodField(
        help_text='Доступность и оценочная стоимость раннего заезда/позднего выезда — только '
                   'если в запросе переданы start_date и end_date (по ним определяется тариф).'
    )
    guarantee = serializers.SerializerMethodField(
        help_text='Гарантия бронирования выбранного тарифа — только если в запросе переданы '
                   'start_date и end_date. {"type": "none"} — предоплата не настроена, доступна '
                   'только полная оплата. {"type": "prepayment", "deposit_amount": ..., '
                   '"full_amount": ...} — можно выбрать предоплату или полную оплату.'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'category', 'name', 'description', 'capacity', 'area', 'floor',
            'effective', 'main_image', 'media_count', 'price_for_period', 'services', 'checkin_options',
            'guarantee',
        ]

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_main_image(self, obj) -> str | None:
        uploads = obj.get_effective_uploads()
        main_media = uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return absolute_media_url(main_media.file)
        first_image = uploads.filter(media_type='image').first()
        return absolute_media_url(first_image.file) if first_image and first_image.file else None

    def get_media_count(self, obj) -> int:
        return obj.get_effective_uploads().count()

    def _parse_dates(self):
        request = self.context.get('request')
        if not request:
            return None, None
        start = request.query_params.get('start_date')
        end = request.query_params.get('end_date')
        if not start or not end:
            return None, None
        try:
            start_date = datetime.strptime(start, '%Y-%m-%d').date()
            end_date = datetime.strptime(end, '%Y-%m-%d').date()
        except ValueError:
            return None, None
        if start_date >= end_date:
            return None, None
        return start_date, end_date

    def get_price_for_period(self, obj) -> str | None:
        start_date, end_date = self._parse_dates()
        if not start_date:
            return None
        from bookings.utils import get_cheapest_eligible_rate_plan, calculate_price_for_period
        cheapest = get_cheapest_eligible_rate_plan(obj, start_date, end_date, channel='booking_engine')
        if not cheapest:
            return None
        return str(calculate_price_for_period(cheapest, obj, start_date, end_date))

    def get_services(self, obj) -> dict:
        from services.serializers import PublicServiceSerializer
        from services.utils import get_unit_services_breakdown

        rate_plan = None
        start_date, end_date = self._parse_dates()
        if start_date:
            from bookings.utils import get_cheapest_eligible_rate_plan
            rate_plan = get_cheapest_eligible_rate_plan(obj, start_date, end_date, channel='booking_engine')

        breakdown = get_unit_services_breakdown(obj, rate_plan)
        return {
            'included': PublicServiceSerializer(breakdown['included'], many=True).data,
            'optional': PublicServiceSerializer(breakdown['optional'], many=True).data,
        }

    def get_checkin_options(self, obj) -> dict | None:
        start_date, end_date = self._parse_dates()
        if not start_date:
            return None
        from bookings.utils import get_cheapest_eligible_rate_plan, get_early_late_checkin_options
        rate_plan = get_cheapest_eligible_rate_plan(obj, start_date, end_date, channel='booking_engine')
        if not rate_plan:
            return None
        return get_early_late_checkin_options(rate_plan, obj, start_date, end_date)

    def get_guarantee(self, obj) -> dict | None:
        start_date, end_date = self._parse_dates()
        if not start_date:
            return None
        from bookings.utils import get_cheapest_eligible_rate_plan, calculate_price_for_period
        rate_plan = get_cheapest_eligible_rate_plan(obj, start_date, end_date, channel='booking_engine')
        if not rate_plan:
            return None
        if rate_plan.guarantee_type != 'prepayment':
            return {'type': 'none'}
        total_price = calculate_price_for_period(rate_plan, obj, start_date, end_date)
        deposit_amount = rate_plan.calculate_guarantee_amount(obj, start_date, total_price)
        return {
            'type': 'prepayment',
            'deposit_amount': str(deposit_amount),
            'full_amount': str(total_price),
        }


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
    additional_service_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Service.objects.none()),
        required=False, default=list,
        help_text='Доп. платные услуги юнита, не входящие в тариф — стоимость * кол-во суток брони.'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        owner = self.context.get('owner')
        if owner:
            from django.db.models import Q
            self.fields['unit'].queryset = Unit.objects.filter(
                Q(hotel__user=owner) | Q(owner=owner), is_active=True
            )
            self.fields['additional_service_ids'].child.queryset = Service.objects.filter(user=owner)

    def validate(self, data):
        unit = data['unit']
        check_in = data['check_in']
        check_out = data['check_out']

        if check_in >= check_out:
            raise serializers.ValidationError('Дата выезда должна быть позже даты заезда')

        from bookings.utils import is_available_for_dates, get_cheapest_eligible_rate_plan
        if not is_available_for_dates(unit, check_in, check_out):
            raise serializers.ValidationError(f'"{unit.name}" занята на выбранные даты')

        # Виджет — публичный "модуль бронирования": выбираем самый дешёвый
        # из тарифов, у которых available_booking_engine=True и которые
        # покрывают весь период без пробелов в цене.
        rate_plan = get_cheapest_eligible_rate_plan(unit, check_in, check_out, channel='booking_engine')
        if not rate_plan:
            raise serializers.ValidationError(f'"{unit.name}" не продаётся на выбранные даты')
        self._resolved_rate_plan = rate_plan

        additional_services = data.get('additional_service_ids') or []
        if additional_services:
            from units.models import UnitService
            connected_ids = set(
                UnitService.objects.filter(unit=unit, is_available=True).values_list('service_id', flat=True)
            )
            invalid = [s.id for s in additional_services if s.id not in connected_ids]
            if invalid:
                raise serializers.ValidationError(
                    {'additional_service_ids': f'Услуги {invalid} не подключены к этой единице'}
                )

        return data

    def create(self, validated_data):
        import uuid
        from bookings.models import Guest, BookingGuest
        from bookings.notifications import notify_guest_booking_created, notify_owner_booking_created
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

        from services.utils import attach_included_and_free_services, attach_additional_services
        attach_included_and_free_services(booking)
        additional_services = validated_data.get('additional_service_ids') or []
        if additional_services:
            attach_additional_services(booking, additional_services)

        notify_guest_booking_created(booking)
        notify_owner_booking_created(booking)
        return booking


class WidgetBookingPayRequestSerializer(serializers.Serializer):
    """Тело запроса WidgetBookingPayView — задокументировано отдельно для OpenAPI-схемы."""
    token = serializers.UUIDField(
        required=False,
        help_text='guest_access_token брони. Можно передать в query-параметре ?token= вместо тела.'
    )
    payment_type = serializers.ChoiceField(
        choices=[('deposit', 'Предоплата'), ('full', 'Полная оплата')], required=False, default='full',
    )


class WidgetBookingResultSerializer(serializers.ModelSerializer):
    """Что видит гость по своей брони (по guest_access_token)."""
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    paid_amount = serializers.SerializerMethodField(help_text='Сколько уже оплачено (Payment.status=paid)')
    amount_due = serializers.SerializerMethodField(help_text='Остаток к оплате (total_price минус paid_amount)')

    class Meta:
        model = Booking
        fields = [
            'id', 'guest_access_token', 'unit_name', 'check_in', 'check_out',
            'guests_count', 'total_price', 'status', 'paid_amount', 'amount_due', 'created_at'
        ]

    def get_paid_amount(self, obj) -> str:
        return str(obj.get_paid_amount())

    def get_amount_due(self, obj) -> str:
        return str(obj.get_amount_due())
