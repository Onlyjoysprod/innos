# widget/views.py
"""
Публичный API виджетов — без авторизации, доступ определяется по
widget_key конкретного виджета (widget.models.Widget) из URL. Отдельный,
неверсионированный префикс (/api/widget/...), т.к. это контракт для
стороннего встраиваемого кода, а не часть основного /api/v1/.
"""

from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import activate, gettext_lazy as _
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import HasActiveSubscription, IsAccountOwner, resolve_owner_for_write, get_effective_owner
from bookings.models import Booking
from hotels.models import Hotel
from payments.serializers import PaymentSerializer
from units.filters_api import UnitFilter
from units.models import Unit
from .models import Widget
from .serializers import (
    WidgetSerializer, WidgetHotelSerializer, WidgetUnitSerializer,
    WidgetBookingCreateSerializer, WidgetBookingResultSerializer, WidgetBookingPayRequestSerializer,
    WidgetPublicConfigSerializer,
)
from .throttles import WidgetBookingThrottle, WidgetKeyRateThrottle

User = get_user_model()


class WidgetViewSet(viewsets.ModelViewSet):
    """Владельческий CRUD виджетов — /api/v1/widget-configs/."""
    serializer_class = WidgetSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_fields = ['widget_type', 'is_active']
    ordering_fields = ['created_at', 'name']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Widget.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Widget.objects.filter(user=owner) if owner else Widget.objects.none()
        return Widget.objects.filter(user=user.effective_owner)

    def perform_create(self, serializer):
        serializer.save(user=resolve_owner_for_write(self.request))

    @extend_schema(request=None, responses=WidgetSerializer)
    @action(detail=True, methods=['post'])
    def regenerate_key(self, request, pk=None):
        """Перевыпустить widget_key — старые встраивания с прежним ключом перестают работать."""
        widget = self.get_object()
        widget.regenerate_key()
        return Response(self.get_serializer(widget).data)

    @extend_schema(responses=inline_serializer('WidgetEmbedCode', {
        'widget_key': serializers.CharField(),
        'widget_type': serializers.CharField(),
        'embed_code': serializers.CharField(),
    }))
    @action(detail=True, methods=['get'])
    def embed_code(self, request, pk=None):
        """
        Готовый HTML-сниппет со актуальным widget_key/widget_type — сам
        embed-скрипт (JS SDK) появится с фронтенд-частью, здесь только
        валидный шаблон, чтобы не собирать атрибуты вручную.
        """
        widget = self.get_object()
        snippet = (
            f'<div data-innos-widget="{widget.widget_key}" data-widget-type="{widget.widget_type}"></div>\n'
            f'<script src="https://YOUR-DOMAIN/widget/embed.js" data-widget-key="{widget.widget_key}" async></script>'
        )
        return Response({'widget_key': widget.widget_key, 'widget_type': widget.widget_type, 'embed_code': snippet})


def _domain_matches(hostname, pattern):
    hostname, pattern = hostname.lower(), pattern.lower().lstrip('.')
    if pattern.startswith('*.'):
        return hostname == pattern[2:] or hostname.endswith(pattern[1:])
    return hostname == pattern


def _check_widget_origin(widget, request):
    """
    widget_key виден в исходнике HTML любого встраивающего сайта — если
    владелец задал allowed_domains, требуем совпадения Origin/Referer.
    Пусто (по умолчанию) — виджет открыт с любого домена, как раньше.
    """
    if not widget.allowed_domains:
        return
    origin = request.META.get('HTTP_ORIGIN') or request.META.get('HTTP_REFERER', '')
    hostname = urlparse(origin).hostname if origin else None
    if not hostname or not any(_domain_matches(hostname, d) for d in widget.allowed_domains):
        raise PermissionDenied(_('Этот виджет не разрешён для использования с этого домена'))


def _get_widget(widget_key, request):
    widget = get_object_or_404(Widget, widget_key=widget_key, is_active=True)
    _check_widget_origin(widget, request)
    valid_languages = {code for code, _label in settings.LANGUAGES}
    lang = request.query_params.get('lang')
    activate(lang if lang in valid_languages else widget.default_language)
    return widget


def _get_widget_booking(widget, pk, token):
    """Бронь виджета, доступная только с правильным guest_access_token."""
    if not token:
        return None
    return Booking.objects.filter(
        Q(unit__hotel__user=widget.user) | Q(unit__owner=widget.user),
        pk=pk, source='widget', guest_access_token=token,
    ).first()


@extend_schema(responses=WidgetPublicConfigSerializer, description='Тип/название/оформление виджета, чтобы embed-скрипт мог сразу применить стили.')
class WidgetPublicConfigView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, widget_key):
        widget = _get_widget(widget_key, request)
        data = {
            'widget_type': widget.widget_type,
            'name': widget.name,
            'theme': widget.get_effective_theme(),
            'search_button_text': widget.search_button_text,
            'layout': widget.layout,
            'layout_breakpoint': widget.layout_breakpoint,
            'catalog_columns': widget.catalog_columns,
            'catalog_rows': widget.catalog_rows,
            'default_language': widget.default_language,
        }
        return Response(WidgetPublicConfigSerializer(data).data)


@extend_schema(description='Публичный список отелей в области действия виджета. Без пагинации — ответ это массив, не {results, count, ...}.')
class WidgetHotelListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetHotelSerializer
    # Только для генерации OpenAPI-схемы (там widget_key недоступен) —
    # в реальных запросах всегда переопределяется get_queryset() ниже.
    queryset = Hotel.objects.none()
    pagination_class = None

    def get_queryset(self):
        widget = _get_widget(self.kwargs['widget_key'], self.request)
        return widget.get_scoped_hotels_queryset()


@extend_schema(description='Публичный список бронируемых единиц в области действия виджета. Без пагинации — ответ это массив, не {results, count, ...} (как и остальной /api/widget/, в отличие от /api/v1/).')
class WidgetUnitListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = UnitFilter
    # Только для генерации OpenAPI-схемы (там widget_key недоступен) —
    # в реальных запросах всегда переопределяется get_queryset() ниже.
    queryset = Unit.objects.none()
    pagination_class = None

    def get_queryset(self):
        widget = _get_widget(self.kwargs['widget_key'], self.request)
        return widget.get_scoped_units_queryset()


class WidgetUnitDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    lookup_url_kwarg = 'unit_id'

    def get_queryset(self):
        widget = _get_widget(self.kwargs['widget_key'], self.request)
        return widget.get_scoped_units_queryset()


class WidgetBookingCreateView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetBookingCreateSerializer
    throttle_classes = [WidgetBookingThrottle, WidgetKeyRateThrottle]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['widget'] = _get_widget(self.kwargs['widget_key'], self.request)
        return context

    @extend_schema(responses=WidgetBookingResultSerializer)
    def post(self, request, *args, **kwargs):
        return self.create(request, *args, **kwargs)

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
    def get(self, request, widget_key, pk):
        widget = _get_widget(widget_key, request)
        token = request.query_params.get('token')
        booking = _get_widget_booking(widget, pk, token)
        if not booking:
            raise ValidationError({'detail': _('Бронь не найдена или неверный token')})
        return Response(WidgetBookingResultSerializer(booking).data)


class WidgetBookingPayView(APIView):
    """POST — гость инициирует оплату своей брони по guest_access_token."""
    permission_classes = [AllowAny]

    @extend_schema(request=WidgetBookingPayRequestSerializer, responses=PaymentSerializer)
    def post(self, request, widget_key, pk):
        widget = _get_widget(widget_key, request)
        token = request.query_params.get('token') or request.data.get('token')
        booking = _get_widget_booking(widget, pk, token)
        if not booking:
            raise ValidationError({'detail': _('Бронь не найдена или неверный token')})

        from payments.services import create_booking_service_fee_payment
        payment = create_booking_service_fee_payment(booking)
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)
