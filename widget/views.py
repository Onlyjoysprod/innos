# widget/views.py
"""
Публичный API виджетов — без авторизации, доступ определяется по
widget_key конкретного виджета (widget.models.Widget) из URL. Отдельный,
неверсионированный префикс (/api/widget/...), т.к. это контракт для
стороннего встраиваемого кода, а не часть основного /api/v1/.
"""

from datetime import datetime
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import activate, gettext_lazy as _
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer, OpenApiParameter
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
from units.models import Unit
from .filters import WidgetUnitFilter, WidgetFilter
from .models import Widget
from .serializers import (
    WidgetSerializer, WidgetHotelSerializer, WidgetUnitSerializer,
    WidgetBookingCreateSerializer, WidgetBookingResultSerializer, WidgetBookingPayRequestSerializer,
    WidgetPublicConfigSerializer, WidgetAvailabilityResponseSerializer,
)
from .throttles import WidgetBookingThrottle, WidgetKeyRateThrottle

User = get_user_model()


class WidgetViewSet(viewsets.ModelViewSet):
    """Владельческий CRUD виджетов — /api/v1/widget-configs/."""
    serializer_class = WidgetSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = WidgetFilter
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
        """
        Лимит виджетов — по тарифу владельца, та же схема, что и max_hotels/max_units.
        widget_type='button' не считается — это ключ сайта для точечных кнопок
        (data-innos-book-unit), а не полноценный встраиваемый виджет.
        """
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        widget_count = Widget.objects.filter(user=user).exclude(widget_type='button').count()
        if widget_count >= tariff.max_widgets:
            raise ValidationError({
                'detail': _(
                    'Вы достигли лимита виджетов по вашему тарифу "%(name)s". Максимум: %(max)s.'
                ) % {'name': tariff.name, 'max': tariff.max_widgets}
            })

        serializer.save(user=user)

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
        'is_placeholder_domain': serializers.BooleanField(),
    }))
    @action(detail=True, methods=['get'])
    def embed_code(self, request, pk=None):
        """
        Готовый HTML-сниппет со актуальным widget_key/widget_type. Домен
        берётся из settings.WIDGET_EMBED_URL (отдельная настройка, не
        BASE_URL/FRONTEND_URL — те про API и admin-панель) — не задан,
        значит реальный домен ещё не подключен, отдаём плейсхолдер и явный
        флаг is_placeholder_domain, чтобы фронт не угадывал по содержимому
        строки. embed.js отдаётся с КОРНЯ статики виджета, без префикса
        /widget/ (apps/widget/dist собирает единственный файл dist/embed.js,
        docker/spa.Caddyfile — `root * /srv`, без под-пути).
        """
        widget = self.get_object()
        embed_domain = settings.WIDGET_EMBED_URL.rstrip('/') if settings.WIDGET_EMBED_URL else 'https://YOUR-DOMAIN'
        if widget.widget_type == 'button':
            # Ключ сайта, а не полноценный виджет — сам ничего не рендерит,
            # только даёт embed.js найти data-innos-book-unit кнопки на странице.
            snippet = f'<script src="{embed_domain}/embed.js" data-innos-button-key="{widget.widget_key}" async></script>'
        else:
            snippet = (
                f'<div data-innos-widget="{widget.widget_key}" data-widget-type="{widget.widget_type}"></div>\n'
                f'<script src="{embed_domain}/embed.js" data-widget-key="{widget.widget_key}" async></script>'
            )
        return Response({
            'widget_key': widget.widget_key,
            'widget_type': widget.widget_type,
            'embed_code': snippet,
            'is_placeholder_domain': not bool(settings.WIDGET_EMBED_URL),
        })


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

        from rateplans.models import RatePlan
        scoped_units = widget.get_scoped_units_queryset()
        early_late_qs = RatePlan.objects.filter(
            is_active=True, available_booking_engine=True, rate_plan_units__unit__in=scoped_units,
        )

        data = {
            'widget_type': widget.widget_type,
            'name': widget.name,
            'theme': widget.get_effective_theme(),
            'search_button_text': widget.search_button_text,
            'layout': widget.layout,
            'layout_breakpoint': widget.layout_breakpoint,
            'catalog_cards_per_slide': widget.catalog_cards_per_slide,
            'default_language': widget.default_language,
            'early_checkin_available': early_late_qs.filter(early_checkin_enabled=True).exists(),
            'late_checkout_available': early_late_qs.filter(late_checkout_enabled=True).exists(),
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


@extend_schema(
    description='Публичный список бронируемых единиц в области действия виджета. Без пагинации — ответ это массив, не {results, count, ...} (как и остальной /api/widget/, в отличие от /api/v1/).',
    parameters=[
        OpenApiParameter(
            'rate_plan_id', OpenApiTypes.INT, required=False,
            description='Явный выбор тарифа для price_for_period/services/checkin_options/... вместо '
                         'самого дешёвого подходящего (см. WidgetUnit.eligible_rate_plans/rate_plan). '
                         'Работает только вместе с start_date/end_date.',
        ),
        OpenApiParameter(
            'guests_count', OpenApiTypes.INT, required=False,
            description='Общее число гостей (как в теле POST .../book/) — влияет на price_for_period/'
                         'service_fee_amount/guarantee_notice/eligible_rate_plans для тарифов с '
                         'pricing_mode=per_guest и на выбор самого дешёвого подходящего тарифа '
                         '(min_guests/max_guests). Без него — как и раньше, 1 взрослый без детей.',
        ),
        OpenApiParameter(
            'children', OpenApiTypes.INT, required=False, many=True,
            description='Возраст (лет) каждого гостя-ребёнка, повторяющимся параметром '
                         '(?children=5&children=10). Учитывается только вместе с guests_count.',
        ),
    ],
)
class WidgetUnitListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = WidgetUnitFilter
    # Только для генерации OpenAPI-схемы (там widget_key недоступен) —
    # в реальных запросах всегда переопределяется get_queryset() ниже.
    queryset = Unit.objects.none()
    pagination_class = None

    def get_queryset(self):
        widget = _get_widget(self.kwargs['widget_key'], self.request)
        return widget.get_scoped_units_queryset()


@extend_schema(
    parameters=[
        OpenApiParameter('start_date', OpenApiTypes.DATE, required=False, description='Нужен для price_for_period/services/checkin_options/... и eligible_rate_plans/rate_plan'),
        OpenApiParameter('end_date', OpenApiTypes.DATE, required=False),
        OpenApiParameter(
            'rate_plan_id', OpenApiTypes.INT, required=False,
            description='Явный выбор тарифа — см. описание у WidgetUnitListView.',
        ),
        OpenApiParameter(
            'guests_count', OpenApiTypes.INT, required=False,
            description='См. описание у WidgetUnitListView.',
        ),
        OpenApiParameter(
            'children', OpenApiTypes.INT, required=False, many=True,
            description='См. описание у WidgetUnitListView.',
        ),
    ],
)
class WidgetUnitDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = WidgetUnitSerializer
    lookup_url_kwarg = 'unit_id'

    def get_queryset(self):
        widget = _get_widget(self.kwargs['widget_key'], self.request)
        return widget.get_scoped_units_queryset()


MAX_AVAILABILITY_RANGE_DAYS = 366


def _parse_bool_param(request, name):
    raw = request.query_params.get(name)
    return bool(raw) and raw.lower() in ('1', 'true', 'yes')


def _parse_date_param(request, name, required=True):
    raw = request.query_params.get(name)
    if not raw:
        if required:
            raise ValidationError({'detail': _('Нужно указать %(name)s') % {'name': name}})
        return None
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except ValueError:
        raise ValidationError({'detail': _('%(name)s должен быть в формате YYYY-MM-DD') % {'name': name}})


@extend_schema(
    parameters=[
        OpenApiParameter('date_from', OpenApiTypes.DATE, required=True, description='Начало диапазона (YYYY-MM-DD), включительно'),
        OpenApiParameter('date_to', OpenApiTypes.DATE, required=True, description='Конец диапазона (YYYY-MM-DD), включительно'),
        OpenApiParameter(
            'mode', OpenApiTypes.STR, required=False, enum=['checkin', 'checkout'],
            description='checkin (по умолчанию) — какие даты доступны как заезд. checkout — какие '
                         'даты доступны как выезд УЖЕ начатого проживания (требует check_in).',
        ),
        OpenApiParameter(
            'check_in', OpenApiTypes.DATE, required=False,
            description='Обязателен при mode=checkout — уже выбранная гостем дата заезда (YYYY-MM-DD).',
        ),
        OpenApiParameter(
            'early_checkin', OpenApiTypes.BOOL, required=False,
            description='Только при mode=checkin. true — сузить до дат, где хотя бы у одного юнита '
                         'фактически доступен ранний заезд: открыт RatePlanRestriction.'
                         'early_checkin_allowed И в этот день у юнита не выезжает другая бронь (та же '
                         'проверка, что и в WidgetUnit.checkin_options/GET .../units/?early_checkin=true).',
        ),
        OpenApiParameter(
            'late_checkout', OpenApiTypes.BOOL, required=False,
            description='Только при mode=checkout. true — сузить до дат, где хотя бы у одного юнита '
                         'фактически доступен поздний выезд: открыт RatePlanRestriction.'
                         'late_checkout_allowed И в этот день у юнита не заезжает другая бронь (та же '
                         'проверка, что и is_late_checkout_allowed при создании брони).',
        ),
        OpenApiParameter('hotel_id', OpenApiTypes.INT, required=False, description='Сузить до конкретного отеля области виджета'),
        OpenApiParameter('category_id', OpenApiTypes.INT, required=False, description='Сузить до конкретной категории области виджета'),
        OpenApiParameter('unit_id', OpenApiTypes.INT, required=False, description='Сузить до конкретной единицы области виджета'),
    ],
    responses=WidgetAvailabilityResponseSerializer,
    description='Календарь занятости для подсветки в виджете. Без параметров сужения — по всей '
                 'области действия виджета (для виджета бронирования, до выбора юнита); с hotel_id/'
                 'category_id/unit_id — для конкретного объекта (виджет каталога, "посмотреть свободные даты").',
)
class WidgetAvailabilityView(APIView):
    """
    GET — даты, недоступные для заезда (mode=checkin, по умолчанию) или для
    выезда уже начатого проживания (mode=checkout), агрегированно по
    нескольким юнитам (см. bookings.utils.get_unavailable_calendar_dates /
    get_unavailable_checkout_dates — они принципиально разные: заезд
    оценивается по каждому дню независимо, выезд требует непрерывной
    доступности от check_in). Публичный, без авторизации, как и остальной
    /api/widget/ — но существенно тяжелее по вычислениям (дневной цикл по
    диапазону), поэтому диапазон ограничен MAX_AVAILABILITY_RANGE_DAYS;
    общий лимит AnonRateThrottle (30/мин на IP, settings.REST_FRAMEWORK)
    применяется как и к остальным GET виджета.
    """
    permission_classes = [AllowAny]

    def get(self, request, widget_key):
        widget = _get_widget(widget_key, request)

        date_from = _parse_date_param(request, 'date_from')
        date_to = _parse_date_param(request, 'date_to')
        if date_from > date_to:
            raise ValidationError({'detail': _('date_from должен быть не позже date_to')})
        if (date_to - date_from).days > MAX_AVAILABILITY_RANGE_DAYS:
            raise ValidationError({
                'detail': _('Максимальный диапазон — %(max)s дней') % {'max': MAX_AVAILABILITY_RANGE_DAYS}
            })

        mode = request.query_params.get('mode', 'checkin')
        if mode not in ('checkin', 'checkout'):
            raise ValidationError({'detail': _('mode должен быть checkin или checkout')})

        units = widget.get_scoped_units_queryset()
        unit_id = request.query_params.get('unit_id')
        hotel_id = request.query_params.get('hotel_id')
        category_id = request.query_params.get('category_id')
        if unit_id:
            units = units.filter(pk=unit_id)
        if hotel_id:
            units = units.filter(hotel_id=hotel_id)
        if category_id:
            units = units.filter(category_id=category_id)

        from bookings.utils import (
            get_unavailable_calendar_dates, get_unavailable_checkout_dates,
            get_early_checkin_available_dates_by_unit, get_late_checkout_available_dates_by_unit,
        )

        if mode == 'checkout':
            if request.query_params.get('early_checkin'):
                raise ValidationError({'detail': _('early_checkin применим только при mode=checkin')})
            check_in = _parse_date_param(request, 'check_in')

            require_dates_by_unit = None
            if _parse_bool_param(request, 'late_checkout'):
                require_dates_by_unit = get_late_checkout_available_dates_by_unit(units, date_from, date_to)
            unavailable = get_unavailable_checkout_dates(
                units, check_in, date_from, date_to, require_dates_by_unit=require_dates_by_unit,
            )
        else:
            if request.query_params.get('late_checkout'):
                raise ValidationError({'detail': _('late_checkout применим только при mode=checkout')})

            require_dates_by_unit = None
            if _parse_bool_param(request, 'early_checkin'):
                require_dates_by_unit = get_early_checkin_available_dates_by_unit(units, date_from, date_to)
            unavailable = get_unavailable_calendar_dates(
                units, date_from, date_to, require_dates_by_unit=require_dates_by_unit,
            )

        return Response({'unavailable_dates': [d.isoformat() for d in unavailable]})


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
