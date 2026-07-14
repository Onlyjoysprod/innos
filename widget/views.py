# widget/views.py
"""
Публичный API виджета бронирования — без авторизации, доступ определяется
по public_key владельца из URL. Отдельный, неверсионированный префикс
(/api/widget/...), т.к. это контракт для стороннего встраиваемого кода,
а не часть основного /api/v1/.
"""

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.models import Booking
from hotels.models import Hotel
from payments.serializers import PaymentSerializer
from units.filters_api import UnitFilter
from units.models import Unit
from .serializers import (
    WidgetHotelSerializer, WidgetUnitSerializer,
    WidgetBookingCreateSerializer, WidgetBookingResultSerializer, WidgetBookingPayRequestSerializer,
)
from .throttles import WidgetBookingThrottle

User = get_user_model()


def _get_owner(public_key):
    return get_object_or_404(User, public_key=public_key)


def _get_widget_booking(public_key, pk, token):
    """Бронь виджета, доступная только с правильным guest_access_token."""
    if not token:
        return None
    return Booking.objects.filter(
        Q(unit__hotel__user__public_key=public_key) | Q(unit__owner__public_key=public_key),
        pk=pk, source='widget', guest_access_token=token,
    ).first()


@extend_schema(description='Публичный список отелей владельца. Без пагинации — ответ это массив, не {results, count, ...}.')
class WidgetHotelListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetHotelSerializer
    # Только для генерации OpenAPI-схемы (там public_key недоступен) —
    # в реальных запросах всегда переопределяется get_queryset() ниже.
    queryset = Hotel.objects.none()
    pagination_class = None

    def get_queryset(self):
        owner = _get_owner(self.kwargs['public_key'])
        return Hotel.objects.filter(user=owner, is_active=True)


@extend_schema(description='Публичный список бронируемых единиц владельца. Без пагинации — ответ это массив, не {results, count, ...} (как и остальной /api/widget/, в отличие от /api/v1/).')
class WidgetUnitListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = UnitFilter
    # Только для генерации OpenAPI-схемы (там public_key недоступен) —
    # в реальных запросах всегда переопределяется get_queryset() ниже.
    queryset = Unit.objects.none()
    pagination_class = None

    def get_queryset(self):
        owner = _get_owner(self.kwargs['public_key'])
        return Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner), is_active=True)


class WidgetUnitDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    lookup_url_kwarg = 'unit_id'

    def get_queryset(self):
        owner = _get_owner(self.kwargs['public_key'])
        return Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner), is_active=True)


class WidgetBookingCreateView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetBookingCreateSerializer
    throttle_classes = [WidgetBookingThrottle]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['owner'] = _get_owner(self.kwargs['public_key'])
        return context

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        booking = serializer.save()
        return Response(WidgetBookingResultSerializer(booking).data, status=status.HTTP_201_CREATED)


class WidgetBookingDetailView(APIView):
    """GET — гость смотрит статус своей брони по guest_access_token."""
    permission_classes = [AllowAny]

    @extend_schema(
        description='Статус брони гостя. Параметр запроса: token (guest_access_token).',
        responses=WidgetBookingResultSerializer,
    )
    def get(self, request, public_key, pk):
        token = request.query_params.get('token')
        booking = _get_widget_booking(public_key, pk, token)
        if not booking:
            raise ValidationError({'detail': 'Бронь не найдена или неверный token'})
        return Response(WidgetBookingResultSerializer(booking).data)


class WidgetBookingPayView(APIView):
    """POST — гость инициирует оплату своей брони по guest_access_token."""
    permission_classes = [AllowAny]

    @extend_schema(request=WidgetBookingPayRequestSerializer, responses=PaymentSerializer)
    def post(self, request, public_key, pk):
        token = request.query_params.get('token') or request.data.get('token')
        booking = _get_widget_booking(public_key, pk, token)
        if not booking:
            raise ValidationError({'detail': 'Бронь не найдена или неверный token'})

        payment_type = request.data.get('payment_type', 'full')
        if payment_type not in ['deposit', 'full']:
            raise ValidationError({'detail': 'payment_type должен быть deposit или full'})

        from payments.services import create_widget_booking_payment
        payment = create_widget_booking_payment(booking, payment_type=payment_type)
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)
