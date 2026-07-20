# widget/serializers.py
"""
Публичные (гостевые) сериализаторы — без авторизации, поэтому никаких
внутренних/чувствительных полей (владелец, юр./фискальные данные и т.п.).
"""

from datetime import datetime

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from core.constants import BOOKING_PAYMENT_TYPE_CHOICES
from core.utils import absolute_media_url
from core.validators import validate_phone
from bookings.models import Booking
from hotels.models import Hotel
from units.models import Unit
from services.models import Service
from .models import Widget
from .theme import validate_widget_theme


class WidgetPublicConfigSerializer(serializers.Serializer):
    """Ответ WidgetPublicConfigView — публичный конфиг для embed-скрипта."""
    widget_type = serializers.CharField()
    name = serializers.CharField()
    theme = serializers.DictField()


class WidgetSerializer(serializers.ModelSerializer):
    """CRUD для конфигурации виджета — владельческая сторона (/api/v1/widget-configs/)."""
    widget_key = serializers.CharField(read_only=True)
    effective_theme = serializers.SerializerMethodField(help_text='theme, смёрженная с дефолтами (widget/theme.py)')

    class Meta:
        model = Widget
        fields = [
            'id', 'name', 'widget_type', 'widget_key', 'is_active',
            'hotels', 'units', 'categories', 'theme', 'effective_theme', 'allowed_domains',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'widget_key', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            from units.models import UnitCategory
            owner = request.user.effective_owner
            self.fields['hotels'].queryset = owner.get_accessible_hotels()
            self.fields['units'].queryset = owner.get_accessible_units()
            self.fields['categories'].queryset = UnitCategory.objects.filter(hotel__user=owner)

    def get_effective_theme(self, obj) -> dict:
        return obj.get_effective_theme()

    def validate_theme(self, value):
        validate_widget_theme(value)
        return value

    def validate_allowed_domains(self, value):
        if value and (not isinstance(value, list) or not all(isinstance(d, str) and d.strip() for d in value)):
            raise serializers.ValidationError(_('Ожидается список непустых строк-доменов'))
        return value


class WidgetHotelSerializer(serializers.ModelSerializer):
    logo_url = serializers.ReadOnlyField()
    main_image = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField(help_text='Валюта владельца — единая на весь аккаунт')
    effective = serializers.SerializerMethodField(
        help_text='timezone/language/check_in_time/check_out_time с учётом наследования от владельца'
    )

    class Meta:
        model = Hotel
        fields = [
            'id', 'name', 'description', 'property_type', 'star_rating', 'website',
            'currency', 'effective',
            'phone', 'email', 'country', 'postal_code', 'city', 'address',
            'city_latin', 'address_latin', 'latitude', 'longitude',
            'logo_url', 'main_image',
        ]

    def get_currency(self, obj) -> str:
        return obj.user.currency

    def get_effective(self, obj) -> dict:
        from core.constants import INHERIT_FROM_OWNER_FIELDS
        return {field: obj.get_effective(field) for field in sorted(INHERIT_FROM_OWNER_FIELDS)}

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
    currency = serializers.SerializerMethodField(help_text='Валюта владельца — единая на весь аккаунт')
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
    child_pricing = serializers.SerializerMethodField(
        help_text='Доступность и параметры детских цен для выбранного тарифа (start_date/end_date). '
                   '{"enabled": false} — тариф не поддерживает детей. {"enabled": true, "price_age_from", '
                   '"price_age_to", "max_child_age"} — младше price_age_from бесплатно, price_age_from..'
                   'price_age_to (включительно) по детской цене, старше — как взрослый.'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'category', 'name', 'description', 'adult_capacity', 'child_capacity', 'area', 'floor',
            'effective', 'currency', 'main_image', 'media_count', 'price_for_period', 'services', 'checkin_options',
            'guarantee', 'child_pricing',
        ]

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_currency(self, obj) -> str:
        return obj.user.currency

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

    def get_child_pricing(self, obj) -> dict:
        start_date, end_date = self._parse_dates()
        if not start_date:
            return {'enabled': False}
        from bookings.utils import get_cheapest_eligible_rate_plan, get_effective_child_settings, get_max_child_age
        rate_plan = get_cheapest_eligible_rate_plan(obj, start_date, end_date, channel='booking_engine')
        if not rate_plan or not rate_plan.use_child_pricing:
            return {'enabled': False}
        price_age_from, price_age_to = get_effective_child_settings(obj)
        return {
            'enabled': True,
            # Младше price_age_from — бесплатно (включая 0, если ниже некуда);
            # price_age_from..price_age_to включительно — по детской цене; старше — как взрослый.
            'price_age_from': price_age_from,
            'price_age_to': price_age_to,
            'max_child_age': get_max_child_age(obj),
        }


class WidgetBookingCreateSerializer(serializers.Serializer):
    """Бронирование гостем без авторизации — контакты вместо guest_ids, дети через поле children."""
    unit = serializers.PrimaryKeyRelatedField(queryset=Unit.objects.none())
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    guests_count = serializers.IntegerField(min_value=1, default=1)
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=20, validators=[validate_phone])
    additional_service_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Service.objects.none()),
        required=False, default=list,
        help_text='Доп. платные услуги юнита, не входящие в тариф — стоимость * кол-во суток брони.'
    )
    children = serializers.ListField(
        child=serializers.IntegerField(min_value=0), required=False, default=list,
        help_text='Возраст (лет) каждого гостя-ребёнка, 0 = младенец до 1 года. '
                   'Только если у выбранного тарифа use_child_pricing=True.'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        widget = self.context.get('widget')
        if widget:
            self.fields['unit'].queryset = widget.get_scoped_units_queryset()
            self.fields['additional_service_ids'].child.queryset = Service.objects.filter(user=widget.user)

    def validate(self, data):
        unit = data['unit']
        check_in = data['check_in']
        check_out = data['check_out']

        if check_in >= check_out:
            raise serializers.ValidationError(_('Дата выезда должна быть позже даты заезда'))

        from bookings.utils import is_available_for_dates, get_cheapest_eligible_rate_plan
        if not is_available_for_dates(unit, check_in, check_out):
            raise serializers.ValidationError(_('"%(unit)s" занята на выбранные даты') % {'unit': unit.name})

        children = data.get('children') or []
        adults_count = data['guests_count'] - len(children)

        # Виджет — публичный "модуль бронирования": выбираем самый дешёвый
        # из тарифов, у которых available_booking_engine=True и которые
        # покрывают весь период без пробелов в цене. Известный на этот момент
        # состав гостей (adults_count/children) участвует в сравнении цены
        # для тарифов с pricing_mode='per_guest'.
        rate_plan = get_cheapest_eligible_rate_plan(
            unit, check_in, check_out, channel='booking_engine',
            adults_count=adults_count if adults_count > 0 else 1, child_ages=children,
        )
        if not rate_plan:
            raise serializers.ValidationError(
                _('"%(unit)s" не продаётся на выбранные даты') % {'unit': unit.name}
            )
        self._resolved_rate_plan = rate_plan

        if children:
            if not rate_plan.use_child_pricing:
                raise serializers.ValidationError(
                    {'children': _('Выбранный тариф не поддерживает детские цены')}
                )
            from bookings.utils import get_max_child_age
            max_age = get_max_child_age(unit)
            invalid_ages = [age for age in children if not (0 <= age <= max_age)]
            if invalid_ages:
                raise serializers.ValidationError({
                    'children': _('Возраст ребёнка должен быть от 0 до %(max_age)s лет: %(ages)s') % {
                        'max_age': max_age, 'ages': invalid_ages,
                    }
                })
            if len(children) >= data['guests_count']:
                # Основной гость (контактное лицо) всегда взрослый — на него
                # должно остаться хотя бы одно место в guests_count.
                raise serializers.ValidationError({
                    'children': _('Среди guests_count должен остаться хотя бы 1 взрослый (основной гость)')
                })

        from bookings.utils import validate_occupancy
        validate_occupancy(unit, adults_count=data['guests_count'] - len(children), children_count=len(children))

        additional_services = data.get('additional_service_ids') or []
        if additional_services:
            from units.models import UnitService
            connected_ids = set(
                UnitService.objects.filter(unit=unit, is_available=True).values_list('service_id', flat=True)
            )
            invalid = [s.id for s in additional_services if s.id not in connected_ids]
            if invalid:
                raise serializers.ValidationError({
                    'additional_service_ids': _('Услуги %(ids)s не подключены к этой единице') % {'ids': invalid}
                })

        return data

    def create(self, validated_data):
        import uuid
        from bookings.models import Guest, BookingGuest
        from bookings.notifications import notify_guest_booking_created, notify_owner_booking_created
        from bookings.utils import calculate_price_for_period

        widget = self.context['widget']
        owner = widget.user
        unit = validated_data['unit']
        rate_plan = self._resolved_rate_plan
        children = validated_data.get('children') or []
        adults_count = validated_data['guests_count'] - len(children)

        guest = Guest.objects.create(
            created_by=owner,
            first_name=validated_data['first_name'],
            last_name=validated_data['last_name'],
            email=validated_data['email'],
            phone=validated_data['phone'],
        )
        total_price = calculate_price_for_period(
            rate_plan, unit, validated_data['check_in'], validated_data['check_out'],
            adults_count=adults_count or 1, child_ages=children,
        )
        booking = Booking.objects.create(
            unit=unit,
            rate_plan=rate_plan,
            widget=widget,
            check_in=validated_data['check_in'],
            check_out=validated_data['check_out'],
            guests_count=validated_data['guests_count'],
            total_price=total_price,
            source='widget',
            # awaiting_payment — только если тариф требует предоплату
            # (guarantee_type=prepayment): деньги обязаны пройти через
            # сервис, и до ответа провайдера владелец не может ни
            # подтвердить, ни отменить бронь вручную. Иначе (guarantee_type
            # =none) — деньги через сервис не обязательны, бронь по сути
            # как ручная, стартует как "ожидает подтверждения" (pending).
            status='awaiting_payment' if rate_plan.guarantee_type == 'prepayment' else 'pending',
            guest_access_token=uuid.uuid4(),
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        for age in children:
            BookingGuest.objects.create(booking=booking, child_age=age)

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
    payment_type = serializers.ChoiceField(choices=BOOKING_PAYMENT_TYPE_CHOICES, required=False, default='full')


class WidgetBookingResultSerializer(serializers.ModelSerializer):
    """Что видит гость по своей брони (по guest_access_token)."""
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    paid_amount = serializers.SerializerMethodField(help_text='Сколько уже оплачено (Payment.status=paid)')
    amount_due = serializers.SerializerMethodField(help_text='Остаток к оплате (total_price минус paid_amount)')

    class Meta:
        model = Booking
        fields = [
            'id', 'booking_number', 'guest_access_token', 'unit_name', 'check_in', 'check_out',
            'guests_count', 'total_price', 'status', 'paid_amount', 'amount_due', 'created_at'
        ]

    def get_paid_amount(self, obj) -> str:
        return str(obj.get_paid_amount())

    def get_amount_due(self, obj) -> str:
        return str(obj.get_amount_due())
