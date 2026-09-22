# rateplans/views.py

from datetime import datetime

from django.db import transaction
from django.db.models import ProtectedError, Q
from django.utils.translation import gettext_lazy as _
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiResponse, inline_serializer
from rest_framework import viewsets, status, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from core.permissions import HasActiveSubscription, IsAccountOwner, resolve_owner_for_write, get_effective_owner
from hotels.models import Hotel
from units.models import Unit, UnitCategory
from .models import RatePlan, RatePlanUnit, RatePlanPeriod, RatePlanRestriction, RatePlanCancellationPeriod
from .serializers import (
    RatePlanSerializer, RatePlanUnitSerializer, RatePlanPeriodSerializer, RatePlanRestrictionSerializer,
    RatePlanCancellationPeriodSerializer,
)


class RatePlanViewSet(viewsets.ModelViewSet):
    """
    Тарифные планы владельца. Настройка ценовой стратегии — доступна на
    запись только владельцу (не менеджеру), чтение открыто менеджеру
    (по аналогии с HotelViewSet).
    """
    serializer_class = RatePlanSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filter_backends = [OrderingFilter]
    ordering_fields = ['name', 'created_at']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RatePlan.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return RatePlan.objects.filter(owner=owner) if owner else RatePlan.objects.none()
        return RatePlan.objects.filter(owner=user.effective_owner)

    @transaction.atomic
    def perform_create(self, serializer):
        """
        Лимит тарифных планов — по тарифу владельца, та же схема, что и
        max_widgets. initial_unit_ids (опционально) — сразу подключить
        созданный тариф к перечисленным юнитам, чтобы фронту не нужен был
        отдельный шаг редактирования сразу после создания (см.
        RatePlanSerializer.initial_unit_ids). Транзакция — чтобы невалидный
        unit_id откатывал и уже созданный тариф, а не оставлял его без
        юнитов молча.
        """
        owner = resolve_owner_for_write(self.request)
        self._check_rate_plan_limit(owner)
        initial_unit_ids = serializer.validated_data.pop('initial_unit_ids', [])
        rate_plan = serializer.save(owner=owner)
        if initial_unit_ids:
            units = Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner), id__in=initial_unit_ids)
            found_ids = set(units.values_list('id', flat=True))
            missing = set(initial_unit_ids) - found_ids
            if missing:
                raise ValidationError({
                    'initial_unit_ids': _('Юниты не найдены или не принадлежат вам: %(ids)s') % {
                        'ids': sorted(missing)
                    }
                })
            # .create() в цикле, а не bulk_create — тот же паттерн, что и в
            # attach_category/attach_hotel ниже, проходит RatePlanUnit.clean()
            # (models.py) как и любое другое подключение юнита к тарифу.
            # Дублей в units не бывает даже при повторах в initial_unit_ids —
            # id__in фильтрует по PK, значение встречается в queryset не более
            # одного раза.
            for unit in units:
                RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)

    def _check_rate_plan_limit(self, owner):
        tariff = owner.tariff
        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        rate_plan_count = RatePlan.objects.filter(owner=owner).count()
        if rate_plan_count >= tariff.max_rate_plans:
            raise ValidationError({
                'detail': _(
                    'Вы достигли лимита тарифных планов по вашему тарифу "%(name)s". Максимум: %(max)s.'
                ) % {'name': tariff.name, 'max': tariff.max_rate_plans}
            })

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError({
                'detail': _('Нельзя удалить тариф — по нему есть бронирования (%(count)s шт.). '
                             'Деактивируйте тариф (is_active=false), чтобы скрыть его из продажи, '
                             'не удаляя историю броней.') % {
                    'count': instance.bookings.count()
                }
            })

    @extend_schema(
        request=inline_serializer('RatePlanAttachUnitRequest', {'unit_id': serializers.IntegerField()}),
        responses={201: RatePlanUnitSerializer, 409: OpenApiResponse(description='Тариф уже подключён к этой единице')},
    )
    @action(detail=True, methods=['post'])
    def attach_unit(self, request, pk=None):
        """Подключить тариф к единице (unit_id в теле запроса)."""
        rate_plan = self.get_object()
        unit_id = request.data.get('unit_id')
        if not unit_id:
            raise ValidationError({'detail': _('Необходимо указать unit_id')})

        owner = resolve_owner_for_write(request)
        unit = get_object_or_404(Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner)), id=unit_id)

        if RatePlanUnit.objects.filter(rate_plan=rate_plan, unit=unit).exists():
            return Response({'detail': _('Тариф уже подключён к этой единице')}, status=status.HTTP_409_CONFLICT)

        rate_plan_unit = RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)
        return Response(RatePlanUnitSerializer(rate_plan_unit).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('RatePlanAttachCategoryRequest', {'category_id': serializers.IntegerField()}),
        responses={201: RatePlanUnitSerializer(many=True)},
    )
    @action(detail=True, methods=['post'], pagination_class=None)
    def attach_category(self, request, pk=None):
        """Подключить тариф ко всем единицам категории (category_id в теле запроса)."""
        rate_plan = self.get_object()
        category_id = request.data.get('category_id')
        if not category_id:
            raise ValidationError({'detail': _('Необходимо указать category_id')})

        owner = resolve_owner_for_write(request)
        category = get_object_or_404(UnitCategory.objects.filter(hotel__user=owner), id=category_id)

        units = Unit.objects.filter(category=category)
        already_connected = set(
            RatePlanUnit.objects.filter(rate_plan=rate_plan, unit__in=units).values_list('unit_id', flat=True)
        )
        created = [
            RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)
            for unit in units if unit.id not in already_connected
        ]
        return Response(RatePlanUnitSerializer(created, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('RatePlanAttachHotelRequest', {'hotel_id': serializers.IntegerField()}),
        responses={201: RatePlanUnitSerializer(many=True)},
    )
    @action(detail=True, methods=['post'], pagination_class=None)
    def attach_hotel(self, request, pk=None):
        """Подключить тариф ко всем единицам отеля (hotel_id в теле запроса)."""
        rate_plan = self.get_object()
        hotel_id = request.data.get('hotel_id')
        if not hotel_id:
            raise ValidationError({'detail': _('Необходимо указать hotel_id')})

        owner = resolve_owner_for_write(request)
        hotel = get_object_or_404(Hotel.objects.filter(user=owner), id=hotel_id)

        units = Unit.objects.filter(hotel=hotel)
        already_connected = set(
            RatePlanUnit.objects.filter(rate_plan=rate_plan, unit__in=units).values_list('unit_id', flat=True)
        )
        created = [
            RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)
            for unit in units if unit.id not in already_connected
        ]
        return Response(RatePlanUnitSerializer(created, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        parameters=[OpenApiParameter('unit_id', OpenApiTypes.INT, OpenApiParameter.PATH)],
        request=None,
        responses={204: None},
    )
    @action(detail=True, methods=['delete'], url_path='detach_unit/(?P<unit_id>[^/.]+)')
    def detach_unit(self, request, pk=None, unit_id=None):
        """Отключить тариф от единицы."""
        rate_plan = self.get_object()
        rate_plan_unit = get_object_or_404(RatePlanUnit, rate_plan=rate_plan, unit_id=unit_id)
        rate_plan_unit.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer('RatePlanSetPricesRequest', {
            'start_date': serializers.DateField(),
            'end_date': serializers.DateField(),
            'price': serializers.DecimalField(
                max_digits=10, decimal_places=2, required=False, allow_null=True,
                help_text='null/не передано — очистить цену на диапазон (существующие периоды '
                           'обрезаются/удаляются, новый не создаётся — та же семантика "не продаётся", '
                           'что и при полном отсутствии периода; ответ в этом случае — пустой список)',
            ),
            'child_price': serializers.DecimalField(max_digits=10, decimal_places=2, required=False, allow_null=True),
            'unit_ids': serializers.ListField(child=serializers.IntegerField(), required=False),
        }),
        responses={201: RatePlanPeriodSerializer(many=True)},
    )
    @action(detail=True, methods=['post'], pagination_class=None)
    def set_prices(self, request, pk=None):
        """
        Массово задать (или очистить) цену на период сразу для всех (или
        выбранных) единиц тарифа — по одному вызову set_price_period() на
        каждый подключённый RatePlanUnit, вместо N ручных запросов к
        /rate-plan-periods/. Тело: {"start_date", "end_date", "price",
        "child_price"?, "unit_ids": [опционально]}. price: null (или
        отсутствует) — очистить цену на диапазон (set_price_period()
        освобождает диапазон вместо создания периода — для
        price_mode=manual период без цены невалиден); в ответе такие
        юниты не попадают, при полной очистке ответ — пустой список.
        child_price имеет смысл только при use_child_pricing=True у тарифа.
        """
        rate_plan = self.get_object()
        start_date_str = request.data.get('start_date')
        end_date_str = request.data.get('end_date')
        price = request.data.get('price')
        child_price = request.data.get('child_price')
        unit_ids = request.data.get('unit_ids')
        if not (start_date_str and end_date_str):
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        rpu_qs = RatePlanUnit.objects.filter(rate_plan=rate_plan)
        if unit_ids:
            rpu_qs = rpu_qs.filter(unit_id__in=unit_ids)
        if not rpu_qs.exists():
            detail = _('У тарифа нет подключённых единиц')
            if unit_ids:
                detail = _('У тарифа нет подключённых единиц с указанными unit_ids')
            raise ValidationError({'detail': detail})

        from decimal import Decimal, InvalidOperation
        from .models import set_price_period
        try:
            price = Decimal(str(price)) if price is not None else None
            child_price = Decimal(str(child_price)) if child_price is not None else None
        except InvalidOperation:
            raise ValidationError({'detail': _('price/child_price должны быть числом')})

        periods = [
            set_price_period(rpu, start_date, end_date, price=price, child_price=child_price) for rpu in rpu_qs
        ]
        periods = [p for p in periods if p is not None]
        return Response(RatePlanPeriodSerializer(periods, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('RatePlanSetRestrictionsRequest', {
            'start_date': serializers.DateField(),
            'end_date': serializers.DateField(),
            'sales_closed': serializers.BooleanField(required=False, default=False),
            'checkin_closed': serializers.BooleanField(required=False, default=False),
            'early_checkin_allowed': serializers.BooleanField(required=False, default=False),
            'late_checkout_allowed': serializers.BooleanField(required=False, default=False),
            'unit_ids': serializers.ListField(child=serializers.IntegerField(), required=False),
        }),
        responses={201: RatePlanRestrictionSerializer(many=True)},
    )
    @action(detail=True, methods=['post'], pagination_class=None)
    def set_restrictions(self, request, pk=None):
        """
        Массово задать флаги ограничений на период сразу для всех (или
        выбранных) единиц тарифа — по одному вызову set_restriction() на
        каждый подключённый RatePlanUnit. Тело: {"start_date", "end_date",
        "sales_closed"?, "checkin_closed"?, "early_checkin_allowed"?,
        "late_checkout_allowed"?, "unit_ids"? (опционально)}.
        """
        rate_plan = self.get_object()
        start_date_str = request.data.get('start_date')
        end_date_str = request.data.get('end_date')
        unit_ids = request.data.get('unit_ids')
        if not (start_date_str and end_date_str):
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        rpu_qs = RatePlanUnit.objects.filter(rate_plan=rate_plan)
        if unit_ids:
            rpu_qs = rpu_qs.filter(unit_id__in=unit_ids)
        if not rpu_qs.exists():
            detail = _('У тарифа нет подключённых единиц')
            if unit_ids:
                detail = _('У тарифа нет подключённых единиц с указанными unit_ids')
            raise ValidationError({'detail': detail})

        from .models import set_restriction
        restrictions = [
            set_restriction(
                rpu, start_date, end_date,
                sales_closed=request.data.get('sales_closed', False),
                checkin_closed=request.data.get('checkin_closed', False),
                early_checkin_allowed=request.data.get('early_checkin_allowed', False),
                late_checkout_allowed=request.data.get('late_checkout_allowed', False),
            )
            for rpu in rpu_qs
        ]
        return Response(RatePlanRestrictionSerializer(restrictions, many=True).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('RatePlanDuplicateRequest', {'name': serializers.CharField(required=False)}),
        responses={201: RatePlanSerializer},
    )
    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        """
        Копирует настройки тарифа (цены/скидки, гарантия, штрафы за отмену,
        релиз-период и т.п.) в новый тариф с тем же владельцем — без
        привязанных единиц и без периодов цен/ограничений (их нужно
        подключить и задать отдельно, см. attach_unit/attach_hotel/attach_category
        и set_prices/set_restrictions). Имя нового тарифа — с суффиксом
        «(копия)», можно переопределить через body {"name": "..."}.
        """
        rate_plan = self.get_object()
        self._check_rate_plan_limit(rate_plan.owner)
        exclude = {'id', 'owner', 'created_at', 'updated_at'}
        data = {
            f.name: getattr(rate_plan, f.name)
            for f in rate_plan._meta.fields
            if f.name not in exclude
        }
        data['name'] = request.data.get('name') or f'{rate_plan.name} (копия)'
        new_plan = RatePlan.objects.create(owner=rate_plan.owner, **data)
        new_plan.allowed_managers.set(rate_plan.allowed_managers.all())
        return Response(RatePlanSerializer(new_plan).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                'unit_ids', OpenApiTypes.STR, OpenApiParameter.QUERY, required=True,
                description='Список ID юнитов через запятую, например ?unit_ids=1,2,3',
            ),
            OpenApiParameter('start_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('end_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
        ],
        request=None,
        responses={200: OpenApiResponse(
            description='{unit_id: {"YYYY-MM-DD": день}} за диапазон [start_date, end_date]. '
                         'Юниты, не подключённые к тарифу, тоже присутствуют в ответе '
                         '(price=null, ограничения по умолчанию, occupied=null).',
            response={
                'type': 'object',
                'additionalProperties': {
                    'type': 'object',
                    'additionalProperties': {
                        'type': 'object',
                        'properties': {
                            'price': {'type': 'number', 'nullable': True},
                            'child_price': {'type': 'number', 'nullable': True},
                            'currency': {'type': 'string'},
                            'period_id': {'type': 'integer', 'nullable': True},
                            'sales_closed': {'type': 'boolean'},
                            'checkin_closed': {'type': 'boolean'},
                            'early_checkin_allowed': {'type': 'boolean'},
                            'late_checkout_allowed': {'type': 'boolean'},
                            'restriction_id': {'type': 'integer', 'nullable': True},
                            'occupied': {
                                'type': 'object', 'nullable': True,
                                'properties': {
                                    'booking_id': {'type': 'integer'},
                                    'guest_name': {'type': 'string', 'nullable': True},
                                    'check_in': {'type': 'string', 'format': 'date'},
                                    'check_out': {'type': 'string', 'format': 'date'},
                                    'status': {'type': 'string'},
                                    'total_price': {'type': 'number'},
                                    'paid_amount': {'type': 'number'},
                                    'service_fee_paid_amount': {'type': 'number'},
                                    'amount_due': {'type': 'number'},
                                    'currency': {'type': 'string'},
                                    'guests_need_reconciliation': {'type': 'boolean'},
                                    'requested_early_checkin': {'type': 'boolean'},
                                    'requested_late_checkout': {'type': 'boolean'},
                                },
                            },
                        },
                    },
                },
            },
        )},
    )
    @action(detail=True, methods=['get'], pagination_class=None)
    def calendar(self, request, pk=None):
        """
        Календарь тарифа сразу для нескольких единиц: цена + флаги
        ограничений + занятость по дням за диапазон дат ("шахматка") — чтобы
        фронт не собирал это вручную из отдельных списков и не дёргал
        эндпоинт по одному разу на юнит. Параметры (обязательны): unit_ids
        (через запятую), start_date, end_date (YYYY-MM-DD). Юниты, не
        подключённые к тарифу, не отбрасываются — отдаются с price=null.
        """
        rate_plan = self.get_object()
        unit_ids_str = request.query_params.get('unit_ids')
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        if not (unit_ids_str and start_date_str and end_date_str):
            raise ValidationError({'detail': _('Необходимо указать unit_ids, start_date и end_date')})

        try:
            unit_ids = [int(v) for v in unit_ids_str.split(',') if v.strip()]
        except ValueError:
            raise ValidationError({'detail': _('unit_ids должен быть списком целых чисел через запятую')})
        if not unit_ids:
            raise ValidationError({'detail': _('unit_ids не может быть пустым')})

        owner = resolve_owner_for_write(request)
        units = list(Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner), id__in=unit_ids))
        found_ids = {u.id for u in units}
        missing_ids = [uid for uid in unit_ids if uid not in found_ids]
        if missing_ids:
            raise ValidationError({'detail': _('Юниты не найдены: %(ids)s') % {'ids': missing_ids}})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        return Response(rate_plan.get_calendar_bulk(units, start_date, end_date))

    @extend_schema(
        parameters=[
            OpenApiParameter('unit_id', OpenApiTypes.INT, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('check_in', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('check_out', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('adults_count', OpenApiTypes.INT, OpenApiParameter.QUERY, required=True),
            OpenApiParameter(
                'child_ages', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                description='Возраста детей через запятую, например "5,9". Не передано — без детей.',
            ),
            OpenApiParameter(
                'price_adjustment_type', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                description='percent (по умолчанию) или fixed — учитывается, только если задан '
                            'price_adjustment_value.',
            ),
            OpenApiParameter(
                'price_adjustment_value', OpenApiTypes.NUMBER, OpenApiParameter.QUERY, required=False,
                description='Наценка/скидка поверх цены тарифа (положительное — скидка, отрицательное — '
                            'наценка) — только для ручного создания брони с включённой корректировкой цены, '
                            'без неё не передавать.',
            ),
        ],
        responses={200: inline_serializer('RatePlanPricePreviewResponse', {
            'total_price': serializers.DecimalField(max_digits=10, decimal_places=2),
            'currency': serializers.CharField(),
        })},
    )
    @action(detail=True, methods=['get'], pagination_class=None)
    def price_preview(self, request, pk=None):
        """
        Предпросмотр total_price ПРИ СОЗДАНИИ новой брони (форма создания,
        ручная корректировка цены) — брони ещё не существует, в отличие от
        BookingViewSet.price_preview (тот — для переноса уже существующей).
        Та же формула, что реально применит BookingSerializer.create() при
        сохранении (см. bookings.utils.calculate_price_with_adjustment) —
        чтобы предпросмотр не мог разойтись с тем, что реально сохранится.
        """
        from decimal import Decimal, InvalidOperation

        rate_plan = self.get_object()
        if not rate_plan.is_active:
            raise ValidationError({'detail': _('Тариф деактивирован')})

        unit_id = request.query_params.get('unit_id')
        check_in_str = request.query_params.get('check_in')
        check_out_str = request.query_params.get('check_out')
        adults_count_str = request.query_params.get('adults_count')
        if not (unit_id and check_in_str and check_out_str and adults_count_str):
            raise ValidationError({
                'detail': _('Необходимо указать unit_id, check_in, check_out и adults_count')
            })
        try:
            adults_count = int(adults_count_str)
        except ValueError:
            raise ValidationError({'detail': _('adults_count должен быть целым числом')})
        if adults_count < 1:
            raise ValidationError({'detail': _('adults_count должен быть не менее 1')})

        child_ages_str = request.query_params.get('child_ages')
        child_ages = []
        if child_ages_str:
            try:
                child_ages = [int(v) for v in child_ages_str.split(',') if v.strip()]
            except ValueError:
                raise ValidationError({'detail': _('child_ages должен быть списком целых чисел через запятую')})

        try:
            check_in = datetime.strptime(check_in_str, '%Y-%m-%d').date()
            check_out = datetime.strptime(check_out_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if check_out <= check_in:
            raise ValidationError({'detail': _('check_out должен быть позже check_in')})

        price_adjustment_type = request.query_params.get('price_adjustment_type') or 'percent'
        price_adjustment_value_str = request.query_params.get('price_adjustment_value')
        price_adjustment_value = None
        if price_adjustment_value_str:
            try:
                price_adjustment_value = Decimal(price_adjustment_value_str)
            except InvalidOperation:
                raise ValidationError({'detail': _('price_adjustment_value должен быть числом')})

        owner = resolve_owner_for_write(request)
        # Та же фильтрация юнита, что и в остальных местах (BookingSerializer,
        # BookingViewSet.price_preview) — принадлежит владельцу и активен.
        unit = get_object_or_404(Unit, Q(hotel__user=owner) | Q(owner=owner), pk=unit_id, is_active=True)

        from bookings.utils import calculate_price_with_adjustment
        total_price = calculate_price_with_adjustment(
            rate_plan, unit, check_in, check_out, adults_count=adults_count, child_ages=child_ages,
            price_adjustment_type=price_adjustment_type, price_adjustment_value=price_adjustment_value,
        )
        # str() — см. BookingViewSet.price_preview: Decimal вне серилизатора
        # DRF отдаёт через float(), теряя формат ("10000.0" вместо "10000.00").
        return Response({'total_price': str(total_price), 'currency': owner.currency})


class RatePlanPeriodViewSet(viewsets.ModelViewSet):
    """Цены (и флаги доступности) тарифа по периодам — заменяет UnitPriceViewSet."""
    serializer_class = RatePlanPeriodSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filterset_fields = ['rate_plan_unit']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RatePlanPeriod.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return RatePlanPeriod.objects.none()
            return RatePlanPeriod.objects.filter(rate_plan_unit__rate_plan__owner=owner)
        return RatePlanPeriod.objects.filter(rate_plan_unit__rate_plan__owner=user.effective_owner)


class RatePlanRestrictionViewSet(viewsets.ModelViewSet):
    """
    Флаги доступности тарифа по периодам (запрет брони/заезда, ранний
    заезд/поздний выезд) — независимо от цены (RatePlanPeriodViewSet).
    Создание/обновление всегда идёт через set_restriction() (в сериализаторе),
    которая сама разбивает/обрезает пересекающиеся диапазоны.
    """
    serializer_class = RatePlanRestrictionSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filterset_fields = ['rate_plan_unit']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RatePlanRestriction.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return RatePlanRestriction.objects.none()
            return RatePlanRestriction.objects.filter(rate_plan_unit__rate_plan__owner=owner)
        return RatePlanRestriction.objects.filter(rate_plan_unit__rate_plan__owner=user.effective_owner)


class RatePlanCancellationPeriodViewSet(viewsets.ModelViewSet):
    """Переопределение правил аннуляции на конкретные даты заезда."""
    serializer_class = RatePlanCancellationPeriodSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filterset_fields = ['rate_plan']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RatePlanCancellationPeriod.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return RatePlanCancellationPeriod.objects.none()
            return RatePlanCancellationPeriod.objects.filter(rate_plan__owner=owner)
        return RatePlanCancellationPeriod.objects.filter(rate_plan__owner=user.effective_owner)
