# units/views.py

from datetime import datetime, timedelta
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiResponse, inline_serializer
from rest_framework import viewsets, status, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from bookings.models import Booking
from core.pagination import ConfigurablePageSizePagination
from core.permissions import HasActiveSubscription, resolve_owner_for_write, get_effective_owner
from rateplans.models import EARLY_LATE_MODE_CHOICES
from services.models import Service
from services.serializers import PublicServiceSerializer
from uploads.mixins import UploadMixin
from .filters_api import UnitFilter
from .models import Unit, UnitCategory, UnitService, CategoryService
from .serializers import (
    UnitCategorySerializer, UnitSerializer, UnitServiceSerializer,
    CategoryServiceSerializer, EffectiveUnitServiceSerializer,
)


class UnitViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'unit'
    # add_service/services возвращают плоский список услуг (Response(serializer.data),
    # без paginate_queryset()) — без этого drf-spectacular обернул бы схему ответа
    # в Paginated<X>List из-за list_pagination_class ниже (см. UploadMixin.pagination_class).
    unpaginated_actions = UploadMixin.unpaginated_actions | {'add_service', 'services'}
    queryset = Unit.objects.none()
    serializer_class = UnitSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    list_pagination_class = ConfigurablePageSizePagination
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = UnitFilter
    ordering_fields = ['name', 'adult_capacity', 'child_capacity', 'created_at']

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return Unit.objects.none()
            return Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner))
        return user.get_accessible_units()

    def perform_create(self, serializer):
        user = resolve_owner_for_write(self.request)
        hotel = serializer.validated_data.get('hotel')
        tariff = user.tariff

        if hotel and hotel.user != user:
            raise ValidationError({'detail': _('Этот отель не принадлежит вам')})

        if tariff:
            unit_count = Unit.objects.filter(Q(hotel__user=user) | Q(owner=user)).count()
            if unit_count >= tariff.max_units:
                raise ValidationError({
                    'detail': _('Вы достигли лимита бронируемых единиц по вашему тарифу "%(name)s". '
                                'Максимум: %(max)s.') % {'name': tariff.name, 'max': tariff.max_units}
                })

        if hotel:
            serializer.save()
        else:
            serializer.save(owner=user)

    @extend_schema(
        request=inline_serializer('UnitAddServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
            'is_available': serializers.BooleanField(required=False, default=True),
        }),
        responses={
            201: UnitServiceSerializer(many=True),
            409: OpenApiResponse(description='Одна или несколько услуг уже добавлены к этой единице'),
        },
    )
    @action(detail=True, methods=['post'], filter_backends=[])
    def add_service(self, request, pk=None):
        """Добавить услугу(и) к единице"""
        unit = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available', True)

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})

        services = Service.objects.filter(id__in=service_ids, user=request.user.effective_owner)
        if len(services) != len(service_ids):
            found_ids = [s.id for s in services]
            missing = [sid for sid in service_ids if sid not in found_ids]
            raise ValidationError({
                'detail': _('Услуги с ID %(missing)s не найдены или не принадлежат вам') % {'missing': missing}
            })

        existing_services = []
        new_services = []

        for service in services:
            if UnitService.objects.filter(unit=unit, service=service).exists():
                existing_services.append(service.id)
            else:
                new_services.append(service)

        if existing_services:
            return Response({
                'detail': _('Услуги с ID %(ids)s уже добавлены к этой единице') % {'ids': existing_services},
                'already_exists': existing_services,
                'duplicate_ids': existing_services
            }, status=status.HTTP_409_CONFLICT)

        created = []
        for service in new_services:
            unit_service = UnitService.objects.create(
                unit=unit,
                service=service,
                is_available=is_available
            )
            created.append(unit_service)

        serializer = UnitServiceSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('UnitRemoveServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
        }),
        responses={
            200: inline_serializer('UnitRemoveServiceResponse', {
                'deleted': serializers.ListField(child=serializers.IntegerField()),
            }),
            404: OpenApiResponse(description='Одна или несколько услуг не найдены в этой единице'),
        },
    )
    @action(detail=True, methods=['delete'])
    def remove_service(self, request, pk=None):
        """Удалить услугу(и) из единицы"""
        unit = self.get_object()
        service_ids = request.data.get('service_ids', [])

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                unit_service = UnitService.objects.get(unit=unit, service_id=service_id)
                existing.append(unit_service)
            except UnitService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': _('Услуги с ID %(ids)s не найдены в этой единице') % {'ids': not_found},
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        deleted = []
        for unit_service in existing:
            unit_service.delete()
            deleted.append(unit_service.service.id)

        return Response({'deleted': deleted}, status=status.HTTP_200_OK)

    @extend_schema(
        request=inline_serializer('UnitUpdateServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
            'is_available': serializers.BooleanField(),
        }),
        responses={
            200: inline_serializer('UnitUpdateServiceResponse', {
                'updated': inline_serializer('UnitUpdateServiceItem', {
                    'id': serializers.IntegerField(),
                    'service': serializers.IntegerField(),
                    'service_name': serializers.CharField(),
                    'is_available': serializers.BooleanField(),
                }, many=True),
            }),
            404: OpenApiResponse(description='Одна или несколько услуг не найдены в этой единице'),
        },
    )
    @action(detail=True, methods=['patch'])
    def update_service(self, request, pk=None):
        """Обновить доступность услуги(г) в единице"""
        unit = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available')

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})
        if is_available is None:
            raise ValidationError({'detail': _('Необходимо указать is_available')})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                unit_service = UnitService.objects.get(unit=unit, service_id=service_id)
                existing.append(unit_service)
            except UnitService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': _('Услуги с ID %(ids)s не найдены в этой единице') % {'ids': not_found},
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        updated = []
        for unit_service in existing:
            unit_service.is_available = is_available
            unit_service.save()
            updated.append({
                'id': unit_service.id,
                'service': unit_service.service.id,
                'service_name': unit_service.service.name,
                'is_available': unit_service.is_available
            })

        return Response({'updated': updated}, status=status.HTTP_200_OK)

    @extend_schema(request=None, responses={200: UnitServiceSerializer(many=True)})
    @action(detail=True, methods=['get'], filter_backends=[])
    def services(self, request, pk=None):
        """Получить услуги, подключённые НАПРЯМУЮ к этой единице (без учёта категории, см. effective_services)"""
        unit = self.get_object()
        services = unit.unit_services.all()
        serializer = UnitServiceSerializer(services, many=True)
        return Response(serializer.data)

    @extend_schema(request=None, responses={200: EffectiveUnitServiceSerializer(many=True)})
    @action(detail=True, methods=['get'], filter_backends=[])
    def effective_services(self, request, pk=None):
        """
        Итоговый список услуг единицы — объединение услуг, подключённых
        напрямую к юниту, и услуг, подключённых к его категории (если есть),
        см. services.utils.get_effective_unit_services. Именно этот список
        (после отсева is_available=False) фактически доступен как доп.
        опции при бронировании — в отличие от services (только прямые
        подключения без категории).
        """
        from services.utils import get_effective_unit_services
        unit = self.get_object()
        effective = get_effective_unit_services(unit)
        data = [
            {'service': entry['service'], 'is_available': entry['is_available'], 'source': entry['source']}
            for entry in effective.values()
        ]
        return Response(EffectiveUnitServiceSerializer(data, many=True).data)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                'rate_plan_id', OpenApiTypes.INT, OpenApiParameter.QUERY, required=False,
                description='Без него "включены" — только бесплатные услуги юнита, без учёта тарифа.',
            ),
        ],
        responses={200: inline_serializer('UnitServicesBreakdownResponse', {
            'included': PublicServiceSerializer(many=True),
            'optional': PublicServiceSerializer(many=True),
        })},
    )
    @action(detail=True, methods=['get'])
    def services_breakdown(self, request, pk=None):
        """
        Услуги единицы, разбитые на "включены" (бесплатно для гостя — часть
        тарифа или бесплатная услуга юнита) и "дополнительные" (платные,
        можно докупить отдельно). Опционально ?rate_plan_id=<id> — без него
        "включены" только бесплатные услуги юнита.
        """
        from services.utils import get_unit_services_breakdown

        unit = self.get_object()
        rate_plan = None
        rate_plan_id = request.query_params.get('rate_plan_id')
        if rate_plan_id:
            from rateplans.models import RatePlan
            try:
                rate_plan = RatePlan.objects.get(id=rate_plan_id, owner=get_effective_owner(request))
            except RatePlan.DoesNotExist:
                raise ValidationError({'detail': _('Тариф не найден')})

        breakdown = get_unit_services_breakdown(unit, rate_plan)
        return Response({
            'included': PublicServiceSerializer(breakdown['included'], many=True).data,
            'optional': PublicServiceSerializer(breakdown['optional'], many=True).data,
        })

    @extend_schema(
        parameters=[
            OpenApiParameter('rate_plan_id', OpenApiTypes.INT, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('check_in', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('check_out', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
        ],
        responses={200: inline_serializer('UnitCheckinOptionsResponse', {
            'early_checkin': inline_serializer('CheckinOptionDetail', {
                'available': serializers.BooleanField(),
                'mode': serializers.ChoiceField(choices=EARLY_LATE_MODE_CHOICES),
                'estimated_fee': serializers.DecimalField(
                    max_digits=10, decimal_places=2, allow_null=True,
                    help_text='null для mode=hourly (нужен ввод часов, см. available)',
                ),
            }),
            'late_checkout': inline_serializer('CheckoutOptionDetail', {
                'available': serializers.BooleanField(),
                'mode': serializers.ChoiceField(choices=EARLY_LATE_MODE_CHOICES),
                'estimated_fee': serializers.DecimalField(
                    max_digits=10, decimal_places=2, allow_null=True,
                    help_text='null для mode=hourly (нужен ввод часов, см. available)',
                ),
            }),
        })},
    )
    @action(detail=True, methods=['get'])
    def checkin_options(self, request, pk=None):
        """
        Доступность и оценочная стоимость раннего заезда/позднего выезда для
        конкретного тарифа и дат — чтобы фронт мог показать кнопку сразу
        активной/серой, не дожидаясь отказа при создании брони.
        Параметры (обязательны): rate_plan_id, check_in, check_out (YYYY-MM-DD).
        """
        unit = self.get_object()
        rate_plan_id = request.query_params.get('rate_plan_id')
        check_in_str = request.query_params.get('check_in')
        check_out_str = request.query_params.get('check_out')
        if not (rate_plan_id and check_in_str and check_out_str):
            raise ValidationError({'detail': _('Необходимо указать rate_plan_id, check_in и check_out')})

        from rateplans.models import RatePlan
        try:
            rate_plan = RatePlan.objects.get(id=rate_plan_id, owner=get_effective_owner(request))
        except RatePlan.DoesNotExist:
            raise ValidationError({'detail': _('Тариф не найден')})

        try:
            check_in = datetime.strptime(check_in_str, '%Y-%m-%d').date()
            check_out = datetime.strptime(check_out_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})

        from bookings.utils import get_early_late_checkin_options
        return Response(get_early_late_checkin_options(rate_plan, unit, check_in, check_out))

    @extend_schema(
        request=inline_serializer('UnitDuplicateRequest', {
            'name': serializers.CharField(required=False),
        }),
        responses={201: UnitSerializer},
    )
    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        """
        Копирует базовые характеристики единицы (название, вместимость,
        описание и т.п.) в новую единицу — без фото и без тарифных
        привязок (их нужно подключить отдельно, см. RatePlanViewSet.attach_unit).
        Имя — с суффиксом «(копия)», можно переопределить через body {"name": "..."}.
        """
        unit = self.get_object()
        user = request.user.effective_owner
        tariff = user.tariff
        if tariff:
            unit_count = Unit.objects.filter(Q(hotel__user=user) | Q(owner=user)).count()
            if unit_count >= tariff.max_units:
                raise ValidationError({
                    'detail': _('Вы достигли лимита бронируемых единиц по вашему тарифу "%(name)s". '
                                'Максимум: %(max)s.') % {'name': tariff.name, 'max': tariff.max_units}
                })

        exclude = {'id', 'created_at', 'updated_at'}
        data = {
            f.name: getattr(unit, f.name)
            for f in unit._meta.fields
            if f.name not in exclude
        }
        data['name'] = request.data.get('name') or f'{unit.name} (копия)'
        new_unit = Unit.objects.create(**data)
        return Response(UnitSerializer(new_unit, context={'request': request}).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        parameters=[
            OpenApiParameter('start_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('end_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
        ],
        responses={200: OpenApiResponse(
            description='{"YYYY-MM-DD": true/false} по датам [start_date, end_date) — свободен ли юнит '
                         '(нет пересекающихся броней awaiting_payment/pending/confirmed/completed) на эту дату.',
            response={
                'type': 'object',
                'additionalProperties': {'type': 'boolean'},
            },
        )},
    )
    # filter_backends=[] обязателен: UnitFilter (для GET /units/) уже определяет
    # свои start_date/end_date с другой семантикой ("список доступных юнитов") —
    # без сброса они неявно применяются и к этому detail-экшену через
    # get_object()→filter_queryset(), и если ЭТОТ юнит занят в запрошенном
    # диапазоне, filter_available выкидывает его из queryset ДО поиска по pk —
    # 404 вместо ответа с occupied-картой.
    @action(detail=True, methods=['get'], filter_backends=[])
    def availability(self, request, pk=None):
        """
        Получить доступность единицы на заданный период.
        Параметры: start_date, end_date (YYYY-MM-DD)
        Возвращает: { "2026-07-01": true, "2026-07-02": false, ... }

        Занятость учитывает не только ночи [check_in, check_out), но и день
        check_out, если у брони одобрен requested_late_checkout (синхронно
        провалидированный при создании брони факт, а не "запрошено, ждёт
        решения") — см. bookings.utils.is_available_for_dates, та же логика.
        requested_early_checkin отдельного дня не добавляет — конфликт,
        который он создаёт, приходится на сам check_in брони, а тот и так
        уже покрыт обычным циклом по ночам ниже независимо от флага.
        """
        unit = self.get_object()
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')

        if not start_date_str or not end_date_str:
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})

        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        bookings = Booking.objects.filter(
            unit=unit,
            status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
            # check_out__gte (не __gt) — чтобы не потерять брони, задевающие
            # диапазон только через граничный late-checkout день check_out,
            # а не обычными ночами.
            check_in__lt=end_date,
            check_out__gte=start_date,
        )

        occupied_dates = set()
        for booking in bookings:
            day = booking.check_in
            while day < booking.check_out:
                if start_date <= day < end_date:
                    occupied_dates.add(day)
                day += timedelta(days=1)
            if booking.requested_late_checkout and start_date <= booking.check_out < end_date:
                occupied_dates.add(booking.check_out)

        result = {}
        current = start_date
        while current < end_date:
            result[current.isoformat()] = current not in occupied_dates
            current += timedelta(days=1)

        return Response(result)


class UnitCategoryViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'category'
    # add_service/services — та же причина, что и у UnitViewSet выше.
    unpaginated_actions = UploadMixin.unpaginated_actions | {'add_service', 'services'}
    queryset = UnitCategory.objects.none()
    serializer_class = UnitCategorySerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    list_pagination_class = ConfigurablePageSizePagination
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_fields = ['hotel', 'is_active']
    ordering_fields = ['name', 'created_at']

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return UnitCategory.objects.filter(hotel__user=owner) if owner else UnitCategory.objects.none()
        return UnitCategory.objects.filter(hotel__user=user.effective_owner)

    def perform_create(self, serializer):
        hotel = serializer.validated_data.get('hotel')
        if hotel.user != resolve_owner_for_write(self.request):
            raise ValidationError({'detail': _('Этот отель не принадлежит вам')})
        serializer.save()

    @extend_schema(
        request=inline_serializer('CategoryAddServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
            'is_available': serializers.BooleanField(required=False, default=True),
        }),
        responses={
            201: CategoryServiceSerializer(many=True),
            409: OpenApiResponse(description='Одна или несколько услуг уже добавлены к этой категории'),
        },
    )
    @action(detail=True, methods=['post'], filter_backends=[])
    def add_service(self, request, pk=None):
        """
        Добавить услугу(и) сразу ко всем единицам категории. Услуга станет
        доступна каждому юниту категории, у которого для неё нет собственной
        (unit-level) записи — см. services.utils.get_effective_unit_services.
        """
        category = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available', True)

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})

        services = Service.objects.filter(id__in=service_ids, user=request.user.effective_owner)
        if len(services) != len(service_ids):
            found_ids = [s.id for s in services]
            missing = [sid for sid in service_ids if sid not in found_ids]
            raise ValidationError({
                'detail': _('Услуги с ID %(missing)s не найдены или не принадлежат вам') % {'missing': missing}
            })

        existing_services = []
        new_services = []

        for service in services:
            if CategoryService.objects.filter(category=category, service=service).exists():
                existing_services.append(service.id)
            else:
                new_services.append(service)

        if existing_services:
            return Response({
                'detail': _('Услуги с ID %(ids)s уже добавлены к этой категории') % {'ids': existing_services},
                'already_exists': existing_services,
                'duplicate_ids': existing_services
            }, status=status.HTTP_409_CONFLICT)

        created = []
        for service in new_services:
            category_service = CategoryService.objects.create(
                category=category,
                service=service,
                is_available=is_available
            )
            created.append(category_service)

        serializer = CategoryServiceSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('CategoryRemoveServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
        }),
        responses={
            200: inline_serializer('CategoryRemoveServiceResponse', {
                'deleted': serializers.ListField(child=serializers.IntegerField()),
            }),
            404: OpenApiResponse(description='Одна или несколько услуг не найдены в этой категории'),
        },
    )
    @action(detail=True, methods=['delete'])
    def remove_service(self, request, pk=None):
        """Убрать услугу(и) с уровня категории (собственные подключения юнитов не затрагиваются)"""
        category = self.get_object()
        service_ids = request.data.get('service_ids', [])

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                category_service = CategoryService.objects.get(category=category, service_id=service_id)
                existing.append(category_service)
            except CategoryService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': _('Услуги с ID %(ids)s не найдены в этой категории') % {'ids': not_found},
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        deleted = []
        for category_service in existing:
            category_service.delete()
            deleted.append(category_service.service.id)

        return Response({'deleted': deleted}, status=status.HTTP_200_OK)

    @extend_schema(
        request=inline_serializer('CategoryUpdateServiceRequest', {
            'service_ids': serializers.ListField(child=serializers.IntegerField()),
            'is_available': serializers.BooleanField(),
        }),
        responses={
            200: inline_serializer('CategoryUpdateServiceResponse', {
                'updated': inline_serializer('CategoryUpdateServiceItem', {
                    'id': serializers.IntegerField(),
                    'service': serializers.IntegerField(),
                    'service_name': serializers.CharField(),
                    'is_available': serializers.BooleanField(),
                }, many=True),
            }),
            404: OpenApiResponse(description='Одна или несколько услуг не найдены в этой категории'),
        },
    )
    @action(detail=True, methods=['patch'])
    def update_service(self, request, pk=None):
        """Обновить доступность услуги(г) на уровне категории"""
        category = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available')

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': _('service_ids должен быть числом или списком')})

        if not service_ids:
            raise ValidationError({'detail': _('Необходимо указать service_ids')})
        if is_available is None:
            raise ValidationError({'detail': _('Необходимо указать is_available')})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                category_service = CategoryService.objects.get(category=category, service_id=service_id)
                existing.append(category_service)
            except CategoryService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': _('Услуги с ID %(ids)s не найдены в этой категории') % {'ids': not_found},
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        updated = []
        for category_service in existing:
            category_service.is_available = is_available
            category_service.save()
            updated.append({
                'id': category_service.id,
                'service': category_service.service.id,
                'service_name': category_service.service.name,
                'is_available': category_service.is_available
            })

        return Response({'updated': updated}, status=status.HTTP_200_OK)

    @extend_schema(request=None, responses={200: CategoryServiceSerializer(many=True)})
    @action(detail=True, methods=['get'], filter_backends=[])
    def services(self, request, pk=None):
        """Получить все услуги, подключённые на уровне этой категории"""
        category = self.get_object()
        services = category.category_services.all()
        serializer = CategoryServiceSerializer(services, many=True)
        return Response(serializer.data)
