# widget/serializers.py
"""
Публичные (гостевые) сериализаторы — без авторизации, поэтому никаких
внутренних/чувствительных полей (владелец, юр./фискальные данные и т.п.).
"""

from datetime import datetime

from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers

from core.utils import absolute_media_url
from core.validators import validate_phone
from bookings.models import Booking
from hotels.models import Hotel
from rateplans.models import EARLY_LATE_MODE_CHOICES
from units.models import Unit
from services.models import Service
from services.serializers import PublicServiceSerializer
from .models import Widget
from .theme import validate_widget_theme


def _checkin_option_detail_serializer(name):
    return inline_serializer(name, {
        'available': serializers.BooleanField(),
        'mode': serializers.ChoiceField(choices=EARLY_LATE_MODE_CHOICES),
        'estimated_fee': serializers.DecimalField(
            max_digits=10, decimal_places=2, allow_null=True,
            help_text='null для mode=hourly (нужен ввод часов, см. available)',
        ),
    })


class WidgetPublicConfigSerializer(serializers.Serializer):
    """Ответ WidgetPublicConfigView — публичный конфиг для embed-скрипта."""
    widget_type = serializers.CharField()
    name = serializers.CharField()
    theme = serializers.DictField()
    search_button_text = serializers.CharField()
    layout = serializers.CharField()
    layout_breakpoint = serializers.IntegerField()
    catalog_cards_per_slide = serializers.IntegerField()
    default_language = serializers.CharField()
    early_checkin_available = serializers.BooleanField(
        help_text='True, если хотя бы у одного активного тарифа юнита области виджета (годного для '
                   'booking_engine) включён ранний заезд (RatePlan.early_checkin_enabled) — это про '
                   'принципиальную возможность функции, не про доступность на конкретную дату (см. '
                   '?early_checkin=true у GET /api/widget/{widget_key}/availability/). False — фронту '
                   'вообще не нужно показывать переключатель "Ранний заезд".'
    )
    late_checkout_available = serializers.BooleanField(
        help_text='То же самое для позднего выезда (RatePlan.late_checkout_enabled).'
    )


class WidgetSerializer(serializers.ModelSerializer):
    """CRUD для конфигурации виджета — владельческая сторона (/api/v1/widget-configs/)."""
    widget_key = serializers.CharField(read_only=True)
    effective_theme = serializers.SerializerMethodField(help_text='theme, смёрженная с дефолтами (widget/theme.py)')

    class Meta:
        model = Widget
        fields = [
            'id', 'name', 'widget_type', 'widget_key', 'is_active',
            'hotels', 'units', 'categories', 'theme', 'effective_theme', 'allowed_domains',
            'search_button_text', 'layout', 'layout_breakpoint',
            'catalog_cards_per_slide', 'default_language',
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


class WidgetAvailabilityResponseSerializer(serializers.Serializer):
    """Ответ WidgetAvailabilityView — только недоступные даты, остальное в диапазоне свободно."""
    unavailable_dates = serializers.ListField(child=serializers.DateField())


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
    images = serializers.SerializerMethodField(help_text='Все фото единицы, is_main первым')
    media_count = serializers.SerializerMethodField()
    category_name = serializers.SerializerMethodField()
    effective_description = serializers.SerializerMethodField(
        help_text='Unit.description, а если оно пусто — описание категории (UnitCategory.description). '
                   'Не зависит от start_date/end_date, отдаётся всегда (в отличие от price_for_period и т.п.).'
    )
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
    service_fee_amount = serializers.SerializerMethodField(
        help_text='Сумма сервисного сбора платформы за бронирование этой единицы на выбранные даты '
                   '(только если в запросе переданы start_date и end_date) — единственное, что гость '
                   'платит через наш платёжный интерфейс; стоимость проживания — напрямую владельцу, '
                   'вне сервиса. "0" — сбор не настроен, шаг оплаты при бронировании не нужен вовсе.'
    )
    guarantee_notice = serializers.SerializerMethodField(
        help_text='Гарантия бронирования выбранного тарифа (только если переданы start_date/end_date). '
                   'null — гарантия не настроена. {"required": true, "amount": "..."} — у тарифа настроен '
                   'депозит: гость должен быть уведомлён, что внесёт эту сумму ЛИЧНО владельцу, когда тот '
                   'свяжется с ним для подтверждения брони — через наш платёжный интерфейс эта сумма не '
                   'списывается (см. service_fee_amount — единственное, что оплачивается сразу).'
    )
    child_pricing = serializers.SerializerMethodField(
        help_text='Доступность и параметры детских цен для выбранного тарифа (start_date/end_date). '
                   '{"enabled": false} — тариф не поддерживает детей. {"enabled": true, "price_age_from", '
                   '"price_age_to", "max_child_age"} — младше price_age_from бесплатно, price_age_from..'
                   'price_age_to (включительно) по детской цене, старше — как взрослый.'
    )
    rate_plan = serializers.SerializerMethodField(
        help_text='Тариф, по которому посчитаны price_for_period/services/checkin_options/... — тот же '
                   'самый дешёвый подходящий тариф по умолчанию, либо явно выбранный через ?rate_plan_id= '
                   '(см. eligible_rate_plans). null — start_date/end_date не переданы или подходящего '
                   'тарифа нет (в т.ч. если ?rate_plan_id= указывает на тариф, не входящий в eligible_rate_plans).'
    )
    eligible_rate_plans = serializers.SerializerMethodField(
        help_text='ВСЕ тарифы, подходящие для booking_engine на выбранные даты (не только самый дешёвый) — '
                   'с ценой за период по каждому, чтобы гость мог выбрать конкретный тариф и передать его id '
                   'в ?rate_plan_id=. Пустой список — start_date/end_date не переданы или подходящих тарифов нет.'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'category', 'category_name', 'name', 'description', 'effective_description',
            'adult_capacity', 'child_capacity',
            'area', 'floor', 'effective', 'currency', 'main_image', 'images', 'media_count', 'price_for_period',
            'services', 'checkin_options', 'service_fee_amount', 'guarantee_notice', 'child_pricing',
            'rate_plan', 'eligible_rate_plans',
        ]

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_effective_description(self, obj) -> str | None:
        return obj.description or (obj.category.description if obj.category_id else None)

    def get_currency(self, obj) -> str:
        return obj.user.currency

    def get_main_image(self, obj) -> str | None:
        uploads = obj.get_effective_uploads()
        main_media = uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return absolute_media_url(main_media.file)
        first_image = uploads.filter(media_type='image').first()
        return absolute_media_url(first_image.file) if first_image and first_image.file else None

    def get_images(self, obj) -> list[str]:
        uploads = obj.get_effective_uploads().filter(media_type='image').order_by('-is_main')
        return [absolute_media_url(upload.file) for upload in uploads if upload.file]

    def get_media_count(self, obj) -> int:
        return obj.get_effective_uploads().count()

    def get_category_name(self, obj) -> str | None:
        return obj.category.name if obj.category_id else None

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

    def _parse_guest_composition(self):
        """
        (adults_count, child_ages) из query-параметров guests_count/children
        — guests_count это ОБЩЕЕ число гостей (как в WidgetBookingCreateSerializer),
        children — возраст (лет) каждого гостя-ребёнка, повторяющимся
        параметром (?children=5&children=10). Без guests_count состав
        неизвестен (гость ещё не дошёл до выбора) — как и раньше,
        эквивалентно 1 взрослому без детей, чтобы не ломать существующих
        клиентов виджета, не передающих эти параметры.
        """
        request = self.context.get('request')
        if not request:
            return 1, []
        raw_guests_count = request.query_params.get('guests_count')
        if raw_guests_count is None:
            return 1, []
        try:
            guests_count = int(raw_guests_count)
        except ValueError:
            return 1, []
        children = []
        for raw_age in request.query_params.getlist('children'):
            try:
                age = int(raw_age)
            except ValueError:
                continue
            if age >= 0:
                children.append(age)
        adults_count = guests_count - len(children)
        return (adults_count if adults_count > 0 else 1), children

    def _resolve_eligible_and_rate_plan(self, obj):
        """
        (eligible_rate_plans, resolved_rate_plan) для юнита — единая точка
        выбора тарифа, переиспользуемая ВСЕМИ полями ниже (price_for_period,
        services, checkin_options, service_fee_amount, guarantee_notice,
        child_pricing, rate_plan, eligible_rate_plans), чтобы они не могли
        разъехаться между собой (каждое поле раньше независимо вызывало
        get_cheapest_eligible_rate_plan) и не пересчитывались по многу раз
        на один и тот же юнит за один запрос. Кэшируется на объекте
        сериализатора по unit.pk (сериализатор переиспользуется на весь
        список юнитов при list-сериализации).

        resolved_rate_plan — тариф для остальных полей: ?rate_plan_id, если
        передан И входит в eligible; иначе (без rate_plan_id) — самый
        дешёвый среди eligible по фактическому составу гостей (см.
        _parse_guest_composition — без guests_count это по-прежнему 1
        взрослый без детей). Если rate_plan_id передан, но не входит в
        eligible (или не число) — resolved_rate_plan остаётся None (как при
        отсутствии подходящего тарифа вовсе), без 500.
        """
        cache = self.__dict__.setdefault('_rate_plan_resolution_cache', {})
        if obj.pk in cache:
            return cache[obj.pk]

        start_date, end_date = self._parse_dates()
        if not start_date:
            result = ([], None)
            cache[obj.pk] = result
            return result

        adults_count, children = self._parse_guest_composition()

        from bookings.utils import get_eligible_rate_plans, calculate_price_for_period
        eligible = get_eligible_rate_plans(
            obj, start_date, end_date, channel='booking_engine', guests_count=adults_count + len(children),
        )

        request = self.context.get('request')
        raw_rate_plan_id = request.query_params.get('rate_plan_id') if request else None

        resolved = None
        if raw_rate_plan_id:
            try:
                requested_id = int(raw_rate_plan_id)
            except ValueError:
                requested_id = None
            if requested_id is not None:
                resolved = next((rp for rp in eligible if rp.id == requested_id), None)
            # rate_plan_id явно передан (валидный или нет) — на дефолт
            # (самый дешёвый) не откатываемся, даже если не нашёлся среди
            # eligible: гость выбирал конкретный тариф.
        elif eligible:
            resolved = min(
                eligible,
                key=lambda rp: calculate_price_for_period(
                    rp, obj, start_date, end_date, adults_count=adults_count, child_ages=children,
                )
            )

        result = (eligible, resolved)
        cache[obj.pk] = result
        return result

    def get_price_for_period(self, obj) -> str | None:
        start_date, end_date = self._parse_dates()
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan:
            return None
        adults_count, children = self._parse_guest_composition()
        from bookings.utils import calculate_price_for_period
        return str(calculate_price_for_period(
            rate_plan, obj, start_date, end_date, adults_count=adults_count, child_ages=children,
        ))

    @extend_schema_field(inline_serializer('WidgetUnitServices', {
        'included': PublicServiceSerializer(many=True),
        'optional': PublicServiceSerializer(many=True),
    }))
    def get_services(self, obj) -> dict:
        from services.utils import get_unit_services_breakdown

        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        breakdown = get_unit_services_breakdown(obj, rate_plan)
        return {
            'included': PublicServiceSerializer(breakdown['included'], many=True).data,
            'optional': PublicServiceSerializer(breakdown['optional'], many=True).data,
        }

    @extend_schema_field(inline_serializer('WidgetUnitCheckinOptions', {
        'early_checkin': _checkin_option_detail_serializer('WidgetCheckinOptionDetail'),
        'late_checkout': _checkin_option_detail_serializer('WidgetCheckoutOptionDetail'),
    }, allow_null=True))
    def get_checkin_options(self, obj) -> dict | None:
        start_date, end_date = self._parse_dates()
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan:
            return None
        from bookings.utils import get_early_late_checkin_options
        return get_early_late_checkin_options(rate_plan, obj, start_date, end_date)

    def get_service_fee_amount(self, obj) -> str | None:
        start_date, end_date = self._parse_dates()
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan:
            return None
        adults_count, children = self._parse_guest_composition()
        from bookings.utils import calculate_price_for_period
        from payments.services import get_booking_service_fee_amount
        total_price = calculate_price_for_period(
            rate_plan, obj, start_date, end_date, adults_count=adults_count, child_ages=children,
        )
        return str(get_booking_service_fee_amount(obj.user, total_price))

    def get_guarantee_notice(self, obj) -> dict | None:
        start_date, end_date = self._parse_dates()
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan:
            return None
        adults_count, children = self._parse_guest_composition()
        from bookings.utils import calculate_price_for_period, get_guarantee_notice
        total_price = calculate_price_for_period(
            rate_plan, obj, start_date, end_date, adults_count=adults_count, child_ages=children,
        )
        return get_guarantee_notice(rate_plan, obj, start_date, total_price)

    def get_child_pricing(self, obj) -> dict:
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan or not rate_plan.use_child_pricing:
            return {'enabled': False}
        from bookings.utils import get_effective_child_settings, get_max_child_age
        price_age_from, price_age_to = get_effective_child_settings(obj)
        return {
            'enabled': True,
            # Младше price_age_from — бесплатно (включая 0, если ниже некуда);
            # price_age_from..price_age_to включительно — по детской цене; старше — как взрослый.
            'price_age_from': price_age_from,
            'price_age_to': price_age_to,
            'max_child_age': get_max_child_age(obj),
        }

    @extend_schema_field(inline_serializer('WidgetUnitRatePlan', {
        'id': serializers.IntegerField(),
        'name': serializers.CharField(),
    }, allow_null=True))
    def get_rate_plan(self, obj) -> dict | None:
        _eligible, rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not rate_plan:
            return None
        return {'id': rate_plan.id, 'name': rate_plan.name}

    @extend_schema_field(inline_serializer('WidgetUnitEligibleRatePlan', {
        'id': serializers.IntegerField(),
        'name': serializers.CharField(),
        'price_for_period': serializers.CharField(),
    }, many=True))
    def get_eligible_rate_plans(self, obj) -> list[dict]:
        start_date, end_date = self._parse_dates()
        eligible, _rate_plan = self._resolve_eligible_and_rate_plan(obj)
        if not eligible:
            return []
        adults_count, children = self._parse_guest_composition()
        from bookings.utils import calculate_price_for_period
        return [
            {
                'id': rp.id, 'name': rp.name,
                'price_for_period': str(calculate_price_for_period(
                    rp, obj, start_date, end_date, adults_count=adults_count, child_ages=children,
                )),
            }
            for rp in eligible
        ]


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
    rate_plan_id = serializers.IntegerField(
        required=False, allow_null=True, min_value=1,
        help_text='Явный выбор тарифа — id одного из WidgetUnit.eligible_rate_plans для этих unit/check_in/'
                   'check_out. Не передан — выбирается самый дешёвый подходящий тариф (прежнее поведение, '
                   'полностью обратно совместимо). Передан, но тариф не входит в eligible для этих дат/'
                   'юнита — 400.'
    )
    children = serializers.ListField(
        child=serializers.IntegerField(min_value=0), required=False, default=list,
        help_text='Возраст (лет) каждого гостя-ребёнка, 0 = младенец до 1 года. Доступно для любого '
                   'тарифа; use_child_pricing влияет только на то, начисляется ли отдельная детская '
                   'цена (иначе ребёнок тарифицируется как обычный гость).'
    )
    requested_early_checkin = serializers.BooleanField(
        required=False, default=False,
        help_text='Доступность на выбранные unit/check_in предварительно можно узнать через '
                   'WidgetUnit.checkin_options (early_checkin.available) либо GET '
                   '/api/widget/{widget_key}/availability/?mode=checkin&early_checkin=true.'
    )
    early_checkin_hours = serializers.IntegerField(
        required=False, allow_null=True, min_value=1,
        help_text='Обязательно, если у выбранного тарифа early_checkin_mode=hourly.'
    )
    requested_late_checkout = serializers.BooleanField(
        required=False, default=False,
        help_text='Доступность предварительно — WidgetUnit.checkin_options (late_checkout.available) '
                   'либо GET /api/widget/{widget_key}/availability/?mode=checkout&late_checkout=true.'
    )
    late_checkout_hours = serializers.IntegerField(
        required=False, allow_null=True, min_value=1,
        help_text='Обязательно, если у выбранного тарифа late_checkout_mode=hourly.'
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

        from bookings.utils import (
            is_available_for_dates, get_eligible_rate_plans, get_cheapest_eligible_rate_plan,
        )
        if not is_available_for_dates(unit, check_in, check_out):
            raise serializers.ValidationError(_('"%(unit)s" занята на выбранные даты') % {'unit': unit.name})

        children = data.get('children') or []
        adults_count = data['guests_count'] - len(children)
        effective_adults = adults_count if adults_count > 0 else 1

        # Виджет — публичный "модуль бронирования": по умолчанию выбирает
        # самый дешёвый из тарифов, у которых available_booking_engine=True
        # и которые покрывают весь период без пробелов в цене (известный на
        # этот момент состав гостей участвует в сравнении цены для тарифов с
        # pricing_mode='per_guest'). rate_plan_id — явный выбор гостя из
        # WidgetUnit.eligible_rate_plans вместо этого дефолта; проверяется
        # ровно тем же списком подходящих тарифов (не любой RatePlan по id),
        # чтобы нельзя было подсунуть тариф, физически не продающийся на эти
        # даты/юнит/состав гостей.
        rate_plan_id = data.get('rate_plan_id')
        if rate_plan_id:
            eligible = get_eligible_rate_plans(
                unit, check_in, check_out, channel='booking_engine',
                guests_count=effective_adults + len(children),
            )
            rate_plan = next((rp for rp in eligible if rp.id == rate_plan_id), None)
            if not rate_plan:
                raise serializers.ValidationError({
                    'rate_plan_id': _(
                        'Тариф с id=%(id)s не найден или не подходит для "%(unit)s" на выбранные даты'
                    ) % {'id': rate_plan_id, 'unit': unit.name}
                })
        else:
            rate_plan = get_cheapest_eligible_rate_plan(
                unit, check_in, check_out, channel='booking_engine',
                adults_count=effective_adults, child_ages=children,
            )
            if not rate_plan:
                raise serializers.ValidationError(
                    _('"%(unit)s" не продаётся на выбранные даты') % {'unit': unit.name}
                )
        self._resolved_rate_plan = rate_plan

        # Ранний заезд/поздний выезд — те же правила, что и в BookingSerializer
        # (bookings/serializers.py): доплата и допустимость целиком определены
        # тарифом, поэтому проверяем их здесь, уже зная rate_plan.
        if data.get('requested_early_checkin'):
            if rate_plan.early_checkin_mode == 'hourly' and not data.get('early_checkin_hours'):
                raise serializers.ValidationError({
                    'early_checkin_hours': _('Тариф «%(name)s» требует указать количество часов') % {
                        'name': rate_plan.name,
                    }
                })
            from bookings.utils import is_early_checkin_allowed
            if not is_early_checkin_allowed(rate_plan, unit, check_in):
                raise serializers.ValidationError({
                    'requested_early_checkin': _(
                        'Ранний заезд недоступен на эту дату — тариф не разрешает его для этого '
                        'периода, либо в этот день выезжает другой гость'
                    )
                })
        if data.get('requested_late_checkout'):
            if rate_plan.late_checkout_mode == 'hourly' and not data.get('late_checkout_hours'):
                raise serializers.ValidationError({
                    'late_checkout_hours': _('Тариф «%(name)s» требует указать количество часов') % {
                        'name': rate_plan.name,
                    }
                })
            from bookings.utils import is_late_checkout_allowed
            if not is_late_checkout_allowed(rate_plan, unit, check_out):
                raise serializers.ValidationError({
                    'requested_late_checkout': _(
                        'Поздний выезд недоступен на эту дату — тариф не разрешает его для этого '
                        'периода, либо в этот день заезжает другой гость'
                    )
                })

        if children:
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
            from services.utils import get_effective_unit_services
            connected_ids = {
                sid for sid, entry in get_effective_unit_services(unit).items() if entry['is_available']
            }
            invalid = [s.id for s in additional_services if s.id not in connected_ids]
            if invalid:
                raise serializers.ValidationError({
                    'additional_service_ids': _('Услуги %(ids)s не подключены к этой единице') % {'ids': invalid}
                })

        return data

    def create(self, validated_data):
        import uuid
        from decimal import Decimal
        from bookings.models import BookingGuest
        from bookings.notifications import notify_guest_booking_created, notify_owner_booking_created
        from bookings.utils import calculate_price_for_period, find_or_create_guest

        widget = self.context['widget']
        owner = widget.user
        unit = validated_data['unit']
        rate_plan = self._resolved_rate_plan
        children = validated_data.get('children') or []
        adults_count = validated_data['guests_count'] - len(children)
        requested_early_checkin = validated_data.get('requested_early_checkin', False)
        requested_late_checkout = validated_data.get('requested_late_checkout', False)

        guest = find_or_create_guest(
            owner, validated_data['first_name'], validated_data['last_name'],
            email=validated_data['email'], phone=validated_data['phone'],
        )
        total_price = calculate_price_for_period(
            rate_plan, unit, validated_data['check_in'], validated_data['check_out'],
            adults_count=adults_count or 1, child_ages=children,
        )

        # Доплата за ранний заезд/поздний выезд — по правилам тарифа, поверх
        # стоимости проживания (см. BookingSerializer.create() для той же логики).
        early_checkin_fee = Decimal('0')
        late_checkout_fee = Decimal('0')
        if requested_early_checkin:
            early_checkin_fee = rate_plan.calculate_early_checkin_fee(
                unit, validated_data['check_in'], hours=validated_data.get('early_checkin_hours'),
            )
        if requested_late_checkout:
            late_checkout_fee = rate_plan.calculate_late_checkout_fee(
                unit, validated_data['check_out'], hours=validated_data.get('late_checkout_hours'),
            )
        total_price += early_checkin_fee + late_checkout_fee

        from payments.services import get_booking_service_fee_amount
        service_fee_amount = get_booking_service_fee_amount(owner, total_price)
        booking = Booking.objects.create(
            unit=unit,
            rate_plan=rate_plan,
            widget=widget,
            check_in=validated_data['check_in'],
            check_out=validated_data['check_out'],
            guests_count=validated_data['guests_count'],
            total_price=total_price,
            requested_early_checkin=requested_early_checkin,
            early_checkin_hours=validated_data.get('early_checkin_hours'),
            early_checkin_fee=early_checkin_fee,
            requested_late_checkout=requested_late_checkout,
            late_checkout_hours=validated_data.get('late_checkout_hours'),
            late_checkout_fee=late_checkout_fee,
            source='widget',
            # awaiting_payment — только пока не оплачен сервисный сбор
            # платформы (если он вообще настроен у владельца, см.
            # get_booking_service_fee_amount) — до его оплаты владелец не
            # может ни подтвердить, ни отменить бронь вручную (см.
            # bookings.services). Сбор не настроен (0) — платить нечего,
            # бронь сразу "ожидает подтверждения" (pending), как и ручная.
            status='awaiting_payment' if service_fee_amount > 0 else 'pending',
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
    """
    Тело запроса WidgetBookingPayView — задокументировано отдельно для
    OpenAPI-схемы. Только token — платить нечего выбирать, сумма и есть
    сервисный сбор платформы (см. payments.services.create_booking_service_fee_payment).

    Никакого return_url здесь нет и не будет: страница оплаты (сейчас —
    payments.views_public.TestPaymentPageView, в будущем — хостинг-страница
    реального эквайринга) не умеет и не должна возвращать гостя на сайт
    отеля — виджет встраивается на ЛЮБОЙ сторонний сайт, а платёжная
    страница банка в принципе не открывается во фрейме (X-Frame-Options)
    и обязана открываться отдельным окном/вкладкой поверх него. Фронт
    открывает payment_url через window.open и сам узнаёт результат поллингом
    GET /api/widget/{widget_key}/bookings/{id}/?token= (booking.status:
    awaiting_payment → pending значит успех, → canceled значит отказ/ошибка
    оплаты) — независимо от того, что происходит в открытой сверху вкладке.
    """
    token = serializers.UUIDField(
        required=False,
        help_text='guest_access_token брони. Можно передать в query-параметре ?token= вместо тела.'
    )


class WidgetBookingResultSerializer(serializers.ModelSerializer):
    """Что видит гость по своей брони (по guest_access_token)."""
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    paid_amount = serializers.SerializerMethodField(
        help_text='Сколько уже оплачено владельцу напрямую (payment_type=manual, Payment.status=paid)'
    )
    service_fee_paid_amount = serializers.SerializerMethodField(
        help_text='Сколько оплачено сервисным сбором (payment_type=service_fee) — отдельно от paid_amount, '
                   'но тоже часть total_price и вычитается при расчёте amount_due.'
    )
    amount_due = serializers.SerializerMethodField(
        help_text='Остаток к оплате (total_price минус paid_amount и service_fee_paid_amount вместе)'
    )
    guarantee_notice = serializers.SerializerMethodField(
        help_text='null — гарантия тарифом не настроена. {"required": true, "amount": "..."} — эту сумму '
                   'гость вносит ЛИЧНО владельцу при подтверждении брони, через сервис не списывается.'
    )

    class Meta:
        model = Booking
        fields = [
            'id', 'booking_number', 'guest_access_token', 'unit_name', 'check_in', 'check_out',
            'guests_count', 'total_price', 'status', 'paid_amount', 'service_fee_paid_amount',
            'amount_due', 'currency', 'guarantee_notice', 'created_at',
            'requested_early_checkin', 'early_checkin_hours', 'early_checkin_fee',
            'requested_late_checkout', 'late_checkout_hours', 'late_checkout_fee',
        ]

    def get_guarantee_notice(self, obj) -> dict | None:
        from bookings.utils import get_booking_guarantee_notice
        return get_booking_guarantee_notice(obj)

    def get_paid_amount(self, obj) -> str:
        return str(obj.get_paid_amount())

    def get_service_fee_paid_amount(self, obj) -> str:
        return str(obj.get_service_fee_paid_amount())

    def get_amount_due(self, obj) -> str:
        return str(obj.get_amount_due())
