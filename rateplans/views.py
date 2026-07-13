# rateplans/views.py

from datetime import datetime

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from core.permissions import HasActiveSubscription, IsAccountOwner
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

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return RatePlan.objects.none()
        user = self.request.user
        if user.is_superuser:
            return RatePlan.objects.all()
        return RatePlan.objects.filter(owner=user.effective_owner)

    def perform_create(self, serializer):
        serializer.save(owner=self.request.user.effective_owner)

    @action(detail=True, methods=['post'])
    def attach_unit(self, request, pk=None):
        """Подключить тариф к единице (unit_id в теле запроса)."""
        rate_plan = self.get_object()
        unit_id = request.data.get('unit_id')
        if not unit_id:
            raise ValidationError({'detail': 'Необходимо указать unit_id'})

        owner = request.user.effective_owner
        unit = get_object_or_404(Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner)), id=unit_id)

        if RatePlanUnit.objects.filter(rate_plan=rate_plan, unit=unit).exists():
            return Response({'detail': 'Тариф уже подключён к этой единице'}, status=status.HTTP_409_CONFLICT)

        rate_plan_unit = RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)
        return Response(RatePlanUnitSerializer(rate_plan_unit).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def attach_category(self, request, pk=None):
        """Подключить тариф ко всем единицам категории (category_id в теле запроса)."""
        rate_plan = self.get_object()
        category_id = request.data.get('category_id')
        if not category_id:
            raise ValidationError({'detail': 'Необходимо указать category_id'})

        owner = request.user.effective_owner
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

    @action(detail=True, methods=['post'])
    def attach_hotel(self, request, pk=None):
        """Подключить тариф ко всем единицам отеля (hotel_id в теле запроса)."""
        rate_plan = self.get_object()
        hotel_id = request.data.get('hotel_id')
        if not hotel_id:
            raise ValidationError({'detail': 'Необходимо указать hotel_id'})

        owner = request.user.effective_owner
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

    @action(detail=True, methods=['delete'], url_path='detach_unit/(?P<unit_id>[^/.]+)')
    def detach_unit(self, request, pk=None, unit_id=None):
        """Отключить тариф от единицы."""
        rate_plan = self.get_object()
        rate_plan_unit = get_object_or_404(RatePlanUnit, rate_plan=rate_plan, unit_id=unit_id)
        rate_plan_unit.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'])
    def calendar(self, request, pk=None):
        """
        Календарь тарифа для единицы: цена + флаги ограничений + занятость
        по дням за диапазон дат — чтобы фронт не собирал это вручную из 3
        отдельных списков. Параметры (обязательны): unit_id, start_date,
        end_date (YYYY-MM-DD).
        """
        rate_plan = self.get_object()
        unit_id = request.query_params.get('unit_id')
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        if not (unit_id and start_date_str and end_date_str):
            raise ValidationError({'detail': 'Необходимо указать unit_id, start_date и end_date'})

        owner = request.user.effective_owner
        unit = get_object_or_404(Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner)), id=unit_id)
        if not RatePlanUnit.objects.filter(rate_plan=rate_plan, unit=unit).exists():
            raise ValidationError({'detail': 'Тариф не подключён к этой единице'})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': 'Неверный формат даты, используйте YYYY-MM-DD'})
        if end_date < start_date:
            raise ValidationError({'detail': 'end_date должен быть >= start_date'})

        return Response(rate_plan.get_calendar(unit, start_date, end_date))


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
            return RatePlanPeriod.objects.all()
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
            return RatePlanRestriction.objects.all()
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
            return RatePlanCancellationPeriod.objects.all()
        return RatePlanCancellationPeriod.objects.filter(rate_plan__owner=user.effective_owner)
