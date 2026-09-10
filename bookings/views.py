# bookings/views.py

from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import ProtectedError
from django.utils.translation import gettext_lazy as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiResponse, inline_serializer
from rest_framework import viewsets, status, serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from .models import Guest, Booking, BookingGuest, BookingService
from .serializers import (
    GuestSerializer, BookingSerializer,
    BookingGuestSerializer, BookingServiceSerializer, RecordManualPaymentSerializer,
    RecordManualRefundSerializer, CancelBookingSerializer,
)
from .filters_api import BookingFilter, GuestFilter
from .notifications import (
    notify_guest_booking_created, notify_guest_booking_confirmed, notify_guest_booking_canceled,
    notify_owner_booking_created, notify_owner_booking_confirmed, notify_owner_booking_canceled,
)
from .services import assert_booking_editable, assert_booking_not_completed_for_owner
from core.permissions import (
    IsOwnerOrReadOnly, HasActiveSubscription, resolve_owner_for_write, get_effective_owner,
    get_effective_units_queryset,
)
from services.models import Service


class GuestViewSet(viewsets.ModelViewSet):
    queryset = Guest.objects.none()
    serializer_class = GuestSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = GuestFilter
    ordering_fields = ['last_name', 'first_name', 'created_at']

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Guest.objects.filter(created_by=owner) if owner else Guest.objects.none()
        # created_by хранит владельца аккаунта (а не то, кто именно из
        # команды нажал "создать"), поэтому гостей, добавленных менеджером,
        # видит весь аккаунт — и владелец, и другие менеджеры.
        return Guest.objects.filter(created_by=user.effective_owner)

    def perform_create(self, serializer):
        """
        Дедуп вместо безусловного создания (см. bookings.utils.find_matching_guest —
        та же логика, что и у виджета/импорта с канала продаж). Найден
        существующий гость — доп. поля запроса (документ, дата рождения и
        т.п., если вдруг присланы) на него НЕ переносятся, чтобы не
        перезаписать уже сохранённые данные; сериализатор просто отдаёт
        найденный инстанс как есть. Совпадений нет — создаём нового гостя
        обычным serializer.save() со ВСЕМИ присланными полями (не только
        именем/фамилией/контактами).
        """
        from .utils import find_matching_guest

        data = serializer.validated_data
        owner = resolve_owner_for_write(self.request)
        existing = find_matching_guest(
            owner, data['first_name'], data['last_name'],
            email=data.get('email', ''), phone=data.get('phone', ''),
        )
        if existing:
            serializer.instance = existing
        else:
            serializer.save(created_by=owner)

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError({
                'detail': _('Нельзя удалить гостя — он привязан к бронированиям (%(count)s шт.). '
                             'Сначала уберите его из этих броней.') % {
                    'count': instance.booking_guests.count()
                }
            })


class BookingViewSet(viewsets.ModelViewSet):
    queryset = Booking.objects.none()
    serializer_class = BookingSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = BookingFilter
    ordering_fields = ['check_in', 'check_out', 'created_at', 'total_price', 'status']

    def get_queryset(self):
        return Booking.objects.filter(unit__in=get_effective_units_queryset(self.request)).distinct()

    def perform_destroy(self, instance):
        """Завершённую бронь владелец удалить не может — см. assert_booking_not_completed_for_owner."""
        assert_booking_not_completed_for_owner(instance, self.request.user)
        instance.delete()

    def perform_create(self, serializer):
        """Создание бронирования"""
        unit = serializer.validated_data.get('unit')

        if unit:
            if self.request.user.is_superuser:
                # Отдельно поднимает понятную ошибку, если суперпользователь
                # не указал X-Act-As-User, вместо общего "нельзя бронировать".
                resolve_owner_for_write(self.request)
            if unit not in get_effective_units_queryset(self.request):
                raise ValidationError({
                    'detail': _('Вы не можете бронировать эту единицу')
                })

        # payment_type читаем до save() — BookingSerializer.create() выкидывает
        # его из validated_data перед вызовом Booking.objects.create().
        # Не передан (None) — бронь стартует без платежа (amount_due =
        # total_price), как и обычная бронь; оплата фиксируется отдельно
        # через record_manual_payment, когда владелец её реально получит.
        payment_type = serializer.validated_data.get('payment_type')
        booking = serializer.save()

        if booking.is_manual and payment_type:
            from payments.services import record_manual_booking_payment
            record_manual_booking_payment(booking, payment_type=payment_type)

        # Долг по сервисному сбору НЕ начисляется здесь — только при
        # завершении брони (BookingViewSet.check_out /
        # complete_past_bookings), от финальной total_price на тот момент.
        # См. payments.services.accrue_manual_booking_service_fee_debt.

        notify_guest_booking_created(booking)
        notify_owner_booking_created(booking)

    def perform_update(self, serializer):
        """
        Правки владельца недопустимы, пока бронь awaiting_payment, source=
        channel (см. bookings.services.assert_booking_editable), или бронь
        уже завершена — кроме комментария, его владелец может править даже
        у завершённой брони (см. assert_booking_not_completed_for_owner).
        """
        assert_booking_editable(serializer.instance)
        assert_booking_not_completed_for_owner(
            serializer.instance, self.request.user, changed_fields=serializer.validated_data.keys()
        )
        serializer.save()

    @extend_schema(
        request=inline_serializer('BookingAddGuestRequest', {
            'guest_id': serializers.IntegerField(required=False, allow_null=True),
            'child_age': serializers.IntegerField(required=False, allow_null=True),
            'is_main': serializers.BooleanField(required=False, default=False),
        }),
        responses={201: BookingGuestSerializer},
    )
    @action(detail=True, methods=['post'])
    def add_guest(self, request, pk=None):
        """Добавить взрослого гостя (guest_id) и/или ребёнка (child_age) к бронированию"""
        booking = self.get_object()
        assert_booking_editable(booking)
        assert_booking_not_completed_for_owner(booking, request.user)
        guest_id = request.data.get('guest_id')
        child_age = request.data.get('child_age')
        is_main = request.data.get('is_main', False)

        if not guest_id and child_age is None:
            raise ValidationError({
                'detail': _('Необходимо указать guest_id и/или child_age')
            })

        guest = None
        if guest_id:
            owner = resolve_owner_for_write(request) if request.user.is_superuser else request.user.effective_owner
            guest_qs = Guest.objects.filter(created_by=owner)
            try:
                guest = guest_qs.get(id=guest_id)
            except Guest.DoesNotExist:
                raise ValidationError({
                    'detail': _('Гость не найден или не принадлежит вам')
                })

            if BookingGuest.objects.filter(booking=booking, guest=guest).exists():
                raise ValidationError({
                    'detail': _('Гость уже добавлен к этому бронированию')
                })

        from .utils import validate_occupancy
        current_adults = booking.booking_guests.filter(child_age__isnull=True).count()
        current_children = booking.booking_guests.filter(child_age__isnull=False).count()
        is_child = child_age is not None
        validate_occupancy(
            booking.unit,
            adults_count=current_adults + (0 if is_child else 1),
            children_count=current_children + (1 if is_child else 0),
        )

        booking_guest = BookingGuest.objects.create(
            booking=booking,
            guest=guest,
            is_main=is_main,
            child_age=child_age,
        )
        from .utils import apply_single_guest_pricing
        apply_single_guest_pricing(booking_guest)

        serializer = BookingGuestSerializer(booking_guest)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('BookingRemoveGuestRequest', {
            'guest_id': serializers.IntegerField(required=False, allow_null=True),
            'booking_guest_id': serializers.IntegerField(required=False, allow_null=True),
        }),
        responses={204: None},
    )
    @action(detail=True, methods=['post'])
    def remove_guest(self, request, pk=None):
        """
        Удалить гостя из бронирования — взрослого по guest_id, либо
        любого гостя (включая ребёнка без своего профиля) по booking_guest_id.
        """
        booking = self.get_object()
        assert_booking_editable(booking)
        assert_booking_not_completed_for_owner(booking, request.user)
        guest_id = request.data.get('guest_id')
        booking_guest_id = request.data.get('booking_guest_id')

        if not guest_id and not booking_guest_id:
            raise ValidationError({
                'detail': _('Необходимо указать guest_id или booking_guest_id')
            })

        try:
            if booking_guest_id:
                booking_guest = BookingGuest.objects.get(booking=booking, id=booking_guest_id)
            else:
                booking_guest = BookingGuest.objects.get(booking=booking, guest_id=guest_id)
        except BookingGuest.DoesNotExist:
            raise ValidationError({
                'detail': _('Гость не найден в этом бронировании')
            })

        if booking_guest.is_main:
            raise ValidationError({
                'detail': _('Нельзя удалить основного гостя')
            })

        from .utils import remove_single_guest_pricing
        remove_single_guest_pricing(booking_guest)

        booking_guest.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=inline_serializer('BookingSetMainGuestRequest', {
            'booking_guest_id': serializers.IntegerField(),
        }),
        responses={200: BookingGuestSerializer},
    )
    @action(detail=True, methods=['post'])
    def set_main_guest(self, request, pk=None):
        """
        Переключить контактного гостя (is_main) на другого гостя, уже
        добавленного в бронь (add_guest — для НОВОГО гостя, remove_guest не
        даёт удалить основного, а способа поменять контактного среди уже
        добавленных раньше не было). Флаг снимается с предыдущего
        контактного гостя автоматически — см. BookingGuest.save().
        """
        booking = self.get_object()
        assert_booking_editable(booking)
        assert_booking_not_completed_for_owner(booking, request.user)
        booking_guest_id = request.data.get('booking_guest_id')
        if not booking_guest_id:
            raise ValidationError({'detail': _('Необходимо указать booking_guest_id')})

        try:
            booking_guest = BookingGuest.objects.select_related('guest').get(booking=booking, id=booking_guest_id)
        except BookingGuest.DoesNotExist:
            raise ValidationError({'detail': _('Гость не найден в этом бронировании')})

        if not booking_guest.guest_id:
            raise ValidationError({'detail': _('Ребёнок без профиля не может быть контактным гостем')})
        if not booking_guest.guest.email or not booking_guest.guest.phone:
            raise ValidationError({
                'detail': _('У гостя должны быть заполнены email и телефон, чтобы стать контактным')
            })

        booking_guest.is_main = True
        booking_guest.save()

        return Response(BookingGuestSerializer(booking_guest).data)

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=['post'])
    def send_guest_email(self, request, pk=None):
        """
        «Отправить бронь гостю» — унифицированное письмо со всем составом
        брони уходит контактному гостю ВСЕГДА, независимо от
        Booking.auto_send_guest_emails (тот флаг гасит только автоматическую
        отправку по событиям, см. bookings.notifications).
        """
        booking = self.get_object()
        contact = booking.booking_guests.filter(is_main=True).select_related('guest').first()
        if not contact or not contact.guest_id or not contact.guest.email:
            raise ValidationError({'detail': _('У брони нет контактного гостя с email')})

        from .notifications import notify_guest_booking_summary
        notify_guest_booking_summary(booking)

        return Response({'status': 'sent'})

    @extend_schema(
        request=inline_serializer('BookingAddServiceRequest', {
            'service_id': serializers.IntegerField(),
            'quantity': serializers.IntegerField(required=False, default=1),
            'price_override': serializers.DecimalField(
                max_digits=10, decimal_places=2, required=False, allow_null=True, min_value=Decimal('0'),
            ),
        }),
        responses={201: BookingServiceSerializer},
    )
    @action(detail=True, methods=['post'])
    def add_service(self, request, pk=None):
        """
        Добавить услугу к бронированию — стоимость (price_at_booking * quantity)
        добавляется к total_price. price_override — подключить услугу дешевле
        обычного или вовсе бесплатно (0), не трогая её цену в каталоге —
        например, разовый комплимент гостю.
        """
        booking = self.get_object()
        assert_booking_editable(booking)
        assert_booking_not_completed_for_owner(booking, request.user)
        service_id = request.data.get('service_id')
        quantity = request.data.get('quantity', 1)
        price_override = request.data.get('price_override')

        if not service_id:
            raise ValidationError({
                'detail': _('Необходимо указать service_id')
            })

        owner = resolve_owner_for_write(request) if request.user.is_superuser else request.user.effective_owner
        try:
            service = Service.objects.get(id=service_id, user=owner)
        except Service.DoesNotExist:
            raise ValidationError({
                'detail': _('Услуга не найдена или не принадлежит вам')
            })

        if BookingService.objects.filter(booking=booking, service=service).exists():
            raise ValidationError({
                'detail': _('Услуга уже добавлена к этому бронированию')
            })

        if price_override is not None:
            price_at_booking = Decimal(str(price_override))
            if price_at_booking < 0:
                raise ValidationError({'detail': _('price_override не может быть отрицательным')})
        else:
            price_at_booking = service.price

        booking_service = BookingService.objects.create(
            booking=booking,
            service=service,
            quantity=quantity,
            price_at_booking=price_at_booking,
        )

        added = price_at_booking * quantity
        if added:
            booking.total_price += added
            booking.save(update_fields=['total_price'])

        serializer = BookingServiceSerializer(booking_service)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=inline_serializer('BookingRemoveServiceRequest', {'service_id': serializers.IntegerField()}),
        responses={204: None},
    )
    @action(detail=True, methods=['post'])
    def remove_service(self, request, pk=None):
        """Удалить услугу из бронирования — симметрично вычитает уже начисленную за неё сумму из total_price."""
        booking = self.get_object()
        assert_booking_editable(booking)
        assert_booking_not_completed_for_owner(booking, request.user)
        service_id = request.data.get('service_id')

        if not service_id:
            raise ValidationError({
                'detail': _('Необходимо указать service_id')
            })

        try:
            booking_service = BookingService.objects.get(
                booking=booking,
                service_id=service_id
            )
        except BookingService.DoesNotExist:
            raise ValidationError({
                'detail': _('Услуга не найдена в этом бронировании')
            })

        # Вычитаем сумму, реально начисленную ЭТИМ конкретным подключением
        # (price_at_booking * quantity на момент добавления), а не текущую
        # цену услуги из каталога — она могла с тех пор измениться.
        removed = booking_service.price_at_booking * booking_service.quantity
        booking_service.delete()
        if removed:
            booking.total_price = max(booking.total_price - removed, Decimal('0'))
            booking.save(update_fields=['total_price'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=None,
        responses={200: inline_serializer('BookingConfirmResponse', {'status': serializers.CharField()})},
    )
    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Подтвердить бронирование (только из статуса pending)"""
        booking = self.get_object()
        from .services import confirm_booking
        confirm_booking(booking)
        notify_guest_booking_confirmed(booking)
        notify_owner_booking_confirmed(booking)
        return Response({'status': 'confirmed'})

    @extend_schema(
        request=CancelBookingSerializer,
        responses={200: inline_serializer('BookingCancelResponse', {
            'status': serializers.CharField(),
            'total_paid': serializers.DecimalField(max_digits=10, decimal_places=2),
            'platform_paid': serializers.DecimalField(max_digits=10, decimal_places=2),
            'manual_paid': serializers.DecimalField(max_digits=10, decimal_places=2),
            'penalty_amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            'acquiring_fee_amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            'refund_via_platform': serializers.DecimalField(max_digits=10, decimal_places=2),
            'service_fee_refund_auto': serializers.BooleanField(),
            'owner_settlement_amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            'refunded_payment_ids': serializers.ListField(child=serializers.IntegerField()),
        })},
    )
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Отменить бронирование (только из pending/confirmed — awaiting_payment
        вручную отменить нельзя, см. ниже). Если по брони оплачен сервисный
        сбор платформы и до заезда ещё больше SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN
        дней, а сам сбор оплачен не только что (service_fee_refund_auto=true)
        — сразу запускает автоматический возврат через эквайринг на сумму
        refund_via_platform. Иначе — автовозврат не запускается (без письма
        в поддержку), refunded_payment_ids будет пустым — владелец при
        необходимости сам инициирует возврат через POST /payments/{id}/refund/,
        см. bookings.services.cancel_booking.

        source=channel — особый случай: статус такой брони подчинён каналу
        продаж, у нас нет своего API для синхронной отмены на его стороне.
        Обычный владелец этим же действием НЕ отменяет бронь, а только
        запускает запрос на отмену (письмо в поддержку, идемпотентно — см.
        bookings.services.request_channel_booking_cancellation), ответ —
        {'status': 'cancellation_requested', ...}. Реальную отмену для
        source=channel проводит только суперпользователь (после того как
        поддержка вручную оформила возврат в самом канале) — тогда это
        действие ведёт себя как обычно.
        """
        booking = self.get_object()
        if booking.status == 'awaiting_payment':
            raise ValidationError({
                'detail': _('Бронь ожидает ответа от платёжного провайдера — отменить вручную нельзя')
            })
        serializer = CancelBookingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        comment = serializer.validated_data.get('comment')

        if booking.source == 'channel' and not request.user.is_superuser:
            from .services import request_channel_booking_cancellation
            booking, is_new_request = request_channel_booking_cancellation(booking, comment=comment)
            return Response({
                'status': 'cancellation_requested',
                'cancellation_requested_at': booking.cancellation_requested_at,
                'already_requested': not is_new_request,
            })

        from .services import cancel_booking
        booking, preview, refunded_payments = cancel_booking(
            booking, reason='owner', comment=comment
        )
        notify_guest_booking_canceled(booking)
        notify_owner_booking_canceled(booking)
        preview = {k: v for k, v in preview.items() if k != 'penalty_on_platform'}
        return Response({
            'status': 'canceled',
            **preview,
            'refunded_payment_ids': [p.id for p in refunded_payments],
        })

    @action(detail=True, methods=['get'])
    def cancellation_preview(self, request, pk=None):
        """
        Предпросмотр отмены — сколько вернётся автоматически через эквайринг
        и сколько владелец должен вернуть гостю сам, без реальной отмены брони.
        """
        booking = self.get_object()
        from .services import get_cancellation_preview
        preview = {k: v for k, v in get_cancellation_preview(booking).items() if k != 'penalty_on_platform'}
        return Response(preview)

    @extend_schema(
        parameters=[
            OpenApiParameter('rate_plan_id', OpenApiTypes.INT, OpenApiParameter.QUERY, required=True,
                description='Тариф-кандидат — необязательно текущий тариф брони, должен принадлежать владельцу.'),
            OpenApiParameter('unit_id', OpenApiTypes.INT, OpenApiParameter.QUERY, required=True,
                description='Целевой юнит — может совпадать с текущим, должен принадлежать владельцу.'),
            OpenApiParameter('check_in', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('check_out', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
        ],
        responses={200: inline_serializer('PricePreviewResponse', {
            'total_price': serializers.DecimalField(max_digits=10, decimal_places=2),
            'currency': serializers.CharField(),
        })},
    )
    @action(detail=True, methods=['get'])
    def price_preview(self, request, pk=None):
        """
        Предпросмотр total_price при переносе уже существующей брони на
        другой тариф/юнит/даты (шахматка) — без сохранения. Состав гостей
        берётся из текущих booking_guests брони (это перенос существующей
        брони, а не создание новой) — та же формула, что реально применится
        при сохранении (см. bookings.utils.compute_recalculated_total_price),
        чтобы предпросмотр не мог разойтись с реальным пересчётом.
        """
        # self.get_object() нельзя использовать здесь: он прогоняет
        # self.filter_queryset() (DjangoFilterBackend + BookingFilter) ДО
        # поиска по pk — а у BookingFilter есть свой параметр unit_id
        # (bookings/filters_api.py), фильтрующий по ТЕКУЩЕМУ юниту брони.
        # Query-параметр этого action'а unit_id — целевой юнит-кандидат для
        # переноса — случайно совпадает по имени и подставляется в фильтр
        # вместо своего смысла: если бронь сейчас на юните 53, а переносим
        # на 43 (?unit_id=43), filter_queryset исключает бронь из queryset
        # ДО поиска по pk (unit__id=43 не совпадает с её текущим unit=53) —
        # 404 "No Booking matches the given query." при переносе на любой
        # ДРУГОЙ юнит. self.get_queryset() без filter_queryset() пропускает
        # DjangoFilterBackend целиком.
        from django.shortcuts import get_object_or_404
        booking = get_object_or_404(self.get_queryset(), pk=pk)
        self.check_object_permissions(request, booking)
        owner = get_effective_owner(request)

        rate_plan_id = request.query_params.get('rate_plan_id')
        unit_id = request.query_params.get('unit_id')
        check_in_str = request.query_params.get('check_in')
        check_out_str = request.query_params.get('check_out')
        if not (rate_plan_id and unit_id and check_in_str and check_out_str):
            raise ValidationError({
                'detail': _('Необходимо указать rate_plan_id, unit_id, check_in и check_out')
            })
        try:
            check_in = datetime.strptime(check_in_str, '%Y-%m-%d').date()
            check_out = datetime.strptime(check_out_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})

        from django.db.models import Q
        from django.shortcuts import get_object_or_404
        from rateplans.models import RatePlan
        from units.models import Unit

        # Та же фильтрация, что и в BookingSerializer.__init__ для полей
        # rate_plan/unit (создание/редактирование брони вручную) — тариф и
        # юнит должны принадлежать тому же кабинету, что и сама бронь.
        rate_plan = get_object_or_404(RatePlan, pk=rate_plan_id, owner=owner, is_active=True)
        unit = get_object_or_404(Unit, Q(hotel__user=owner) | Q(owner=owner), pk=unit_id, is_active=True)

        from .utils import compute_recalculated_total_price
        total_price = compute_recalculated_total_price(booking, rate_plan, unit, check_in, check_out)
        # DRF's raw JSON encoder coerces bare Decimal to float (losing
        # trailing-zero precision) when it isn't routed through a
        # DecimalField — stringify explicitly to match the same
        # "1234.00"-style string format total_price already has everywhere
        # else in the API (via ModelSerializer's auto DecimalField).
        return Response({'total_price': str(total_price), 'currency': booking.currency})

    @extend_schema(request=None, responses={200: BookingSerializer})
    @action(detail=True, methods=['post'])
    def check_in(self, request, pk=None):
        """
        Отметить фактическое заселение гостя (только для подтверждённой
        брони). Не раньше даты заезда по брони (booking.check_in) —
        сравнение только по дате в часовом поясе объекта размещения (см.
        core.tz.local_today), время заезда/выезда не учитывается, как и в
        check_out.
        """
        from django.utils import timezone
        from core.tz import local_today
        booking = self.get_object()
        if booking.status != 'confirmed':
            raise ValidationError({'detail': _('Заселить можно только подтверждённую бронь')})
        if booking.actual_check_in_at:
            raise ValidationError({'detail': _('Гость уже заселён')})
        if local_today(booking.unit.get_effective('timezone')) < booking.check_in:
            raise ValidationError({'detail': _('Нельзя отметить заселение раньше даты заезда по брони')})
        booking.actual_check_in_at = timezone.now()
        booking.save()
        return Response(BookingSerializer(booking, context={'request': request}).data)

    @extend_schema(request=None, responses={200: BookingSerializer})
    @action(detail=True, methods=['post'])
    def undo_check_in(self, request, pk=None):
        """
        Отменить отметку заселения (откат «Заселён» → «Не заселён») — на
        случай ошибки на ресепшене. Доступно, только пока гость ещё не
        выселен: после check_out бронь уже completed, откат назад не
        предусмотрен (см. bookings/views.py::BookingViewSet.check_out).
        """
        booking = self.get_object()
        if not booking.actual_check_in_at:
            raise ValidationError({'detail': _('Гость и так не заселён')})
        if booking.actual_check_out_at:
            raise ValidationError({'detail': _('Гость уже выселен — отменить заселение нельзя')})
        booking.actual_check_in_at = None
        booking.save()
        return Response(BookingSerializer(booking, context={'request': request}).data)

    @extend_schema(request=None, responses={200: BookingSerializer})
    @action(detail=True, methods=['post'])
    def check_out(self, request, pk=None):
        """
        Отметить фактическое выселение гостя и завершить бронь. Не раньше
        даты выезда по брони (booking.check_out) — сравнение только по
        дате в часовом поясе объекта размещения (см. core.tz.local_today),
        время заезда/выезда не учитывается.

        Долг по сервисному сбору (для ручных броней, см.
        payments.services.accrue_manual_booking_service_fee_debt) начисляется
        ИМЕННО здесь — от финальной total_price в момент завершения, а не
        при создании брони: завершённую бронь больше нельзя редактировать
        (см. assert_booking_not_completed_for_owner), так что снэпшот суммы
        остаётся верным навсегда.
        """
        from django.utils import timezone
        from core.tz import local_today
        booking = self.get_object()
        if not booking.actual_check_in_at:
            raise ValidationError({'detail': _('Гость ещё не заселён')})
        if booking.actual_check_out_at:
            raise ValidationError({'detail': _('Гость уже выселен')})
        if local_today(booking.unit.get_effective('timezone')) < booking.check_out:
            raise ValidationError({'detail': _('Нельзя отметить выселение раньше даты выезда по брони')})
        booking.actual_check_out_at = timezone.now()
        booking.status = 'completed'
        booking.save()

        if booking.is_manual:
            from payments.services import accrue_manual_booking_service_fee_debt
            accrue_manual_booking_service_fee_debt(booking)

        return Response(BookingSerializer(booking, context={'request': request}).data)

    @action(detail=False, methods=['get'])
    def export(self, request):
        """CSV-выгрузка броней с учётом текущих фильтров/прав (те же query-параметры, что и у списка)."""
        import csv
        from django.http import HttpResponse

        queryset = self.filter_queryset(self.get_queryset()).select_related('unit', 'unit__hotel').prefetch_related(
            'booking_guests__guest'
        )
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="bookings.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Объект', 'Гость', 'Заезд', 'Выезд', 'Статус',
            'Сумма', 'Оплачено', 'Остаток', 'Создано',
        ])
        for booking in queryset:
            main_guest = next(
                (bg.guest for bg in booking.booking_guests.all() if bg.is_main and bg.guest_id), None
            )
            writer.writerow([
                booking.id, booking.unit.name,
                main_guest.get_full_name() if main_guest else '',
                booking.check_in, booking.check_out, booking.get_status_display(),
                booking.total_price, booking.get_paid_amount(), booking.get_amount_due(),
                booking.created_at,
            ])
        return response

    @action(detail=False, methods=['get'], url_path='guests_export')
    def guests_export(self, request):
        """
        CSV-выгрузка по ГОСТЯМ (не по броням) с документами — для передачи
        данных о заезде в МВД. Одна строка на BookingGuest, с теми же
        фильтрами/правами, что и у списка броней (?start_date=, ?status= и
        т.п. через тот же filterset). Гость-ребёнок без своего профиля
        (guest=None, только child_age) — строка есть (возраст виден), но
        без ФИО/документа: у него физически нет Guest, откуда их взять.

        Формат и набор полей ориентировочные (ФИО, дата рождения, пол,
        гражданство, тип/номер/дата выдачи документа, адрес пребывания —
        отель/юнит, даты заезда-выезда) — под конкретный канал подачи
        (Госуслуги API / региональная форма) состав может отличаться,
        сверьте перед реальной подачей.
        """
        import csv
        from django.http import HttpResponse

        queryset = self.filter_queryset(self.get_queryset()).select_related(
            'unit', 'unit__hotel'
        ).prefetch_related('booking_guests__guest')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="guests.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow([
            'Номер брони', 'Отель', 'Юнит', 'Заезд', 'Выезд',
            'Фамилия', 'Имя', 'Отчество', 'Основной гость', 'Возраст ребёнка',
            'Дата рождения', 'Пол', 'Гражданство',
            'Тип документа', 'Номер документа', 'Дата выдачи документа',
        ])
        for booking in queryset:
            for bg in booking.booking_guests.all():
                guest = bg.guest
                writer.writerow([
                    booking.booking_number,
                    booking.unit.hotel.name if booking.unit.hotel_id else '', booking.unit.name,
                    booking.check_in, booking.check_out,
                    guest.last_name if guest else '', guest.first_name if guest else '',
                    (guest.middle_name or '') if guest else '',
                    'да' if bg.is_main else 'нет', bg.child_age if bg.child_age is not None else '',
                    guest.date_of_birth if guest else '', guest.get_gender_display() if guest and guest.gender else '',
                    guest.citizenship if guest else '',
                    guest.get_document_type_display() if guest and guest.document_type else '',
                    guest.document_number if guest else '', guest.document_issue_date if guest else '',
                ])
        return response

    @extend_schema(
        parameters=[
            OpenApiParameter('start_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('end_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter(
                'unit_ids', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                description='Ограничить набор юнитов (через запятую). По умолчанию — все юниты владельца.',
            ),
            OpenApiParameter(
                'include_archived', OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False,
                description='Включить заархивированные (is_active=false) юниты в результат. По умолчанию false.',
            ),
        ],
        responses={200: OpenApiResponse(
            description='{unit_id: {"YYYY-MM-DD": occupied_or_null}} по всем (или выбранным) юнитам '
                         'владельца за диапазон [start_date, end_date] — без цен/ограничений тарифа, '
                         'для дашборда/"шахматки" вне контекста конкретного тарифа.',
            response={
                'type': 'object',
                'additionalProperties': {
                    'type': 'object',
                    'additionalProperties': {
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
        )},
    )
    @action(detail=False, methods=['get'], pagination_class=None)
    def occupancy(self, request):
        """
        Занятость по дням сразу по всем (или выбранным) юнитам владельца —
        без цен/ограничений конкретного тарифа (в отличие от
        RatePlanViewSet.calendar, которая всегда привязана к одному тарифу).
        Параметры: start_date, end_date (обязательны, YYYY-MM-DD), unit_ids
        (опционально, через запятую — иначе все юниты, доступные пользователю).
        """
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        if not (start_date_str and end_date_str):
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        units = get_effective_units_queryset(request)
        if request.query_params.get('include_archived', 'false').lower() != 'true':
            units = units.filter(is_active=True)
        unit_ids_str = request.query_params.get('unit_ids')
        if unit_ids_str:
            try:
                requested_ids = [int(v) for v in unit_ids_str.split(',') if v.strip()]
            except ValueError:
                raise ValidationError({'detail': _('unit_ids должен быть списком целых чисел через запятую')})
            units = units.filter(id__in=requested_ids)

        unit_ids = list(units.values_list('id', flat=True))

        from .utils import get_occupancy_by_unit
        occupancy_by_unit = get_occupancy_by_unit(unit_ids, start_date, end_date)

        all_dates = []
        current = start_date
        while current <= end_date:
            all_dates.append(current.isoformat())
            current += timedelta(days=1)

        result = {}
        for unit_id in unit_ids:
            unit_occupancy = occupancy_by_unit.get(unit_id, {})
            result[unit_id] = {date_iso: unit_occupancy.get(date_iso) for date_iso in all_dates}
        return Response(result)

    @extend_schema(
        parameters=[
            OpenApiParameter('start_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('end_date', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=True),
            OpenApiParameter('unit_ids', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                description='Ограничить набор юнитов (через запятую). По умолчанию — все юниты владельца.'),
            OpenApiParameter('include_archived', OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False,
                description='Включить заархивированные (is_active=false) юниты в результат. По умолчанию false.'),
        ],
        responses={200: OpenApiResponse(
            description='{unit_id: {"YYYY-MM-DD": true/false}} по всем (или выбранным) юнитам владельца '
                         'за диапазон [start_date, end_date] — доступен ли юнит к продаже на эту дату хоть '
                         'по одному из привязанных тарифов (для фона ячеек дэшборда/"шахматки" без выбора '
                         'конкретного тарифа).',
            response={
                'type': 'object',
                'additionalProperties': {
                    'type': 'object',
                    'additionalProperties': {'type': 'boolean'},
                },
            },
        )},
    )
    @action(detail=False, methods=['get'], pagination_class=None)
    def pricing_availability(self, request):
        """
        Агрегированная доступность цен по юниту — true, если хотя бы один
        привязанный тариф (RatePlanUnit) на эту дату имеет проставленную
        цену и не закрыт для продаж (sales_closed=False). Параметры — как у
        occupancy: start_date, end_date (обязательны), unit_ids (опционально).
        """
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        if not (start_date_str and end_date_str):
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})
        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        units = get_effective_units_queryset(request)
        if request.query_params.get('include_archived', 'false').lower() != 'true':
            units = units.filter(is_active=True)
        unit_ids_str = request.query_params.get('unit_ids')
        if unit_ids_str:
            try:
                requested_ids = [int(v) for v in unit_ids_str.split(',') if v.strip()]
            except ValueError:
                raise ValidationError({'detail': _('unit_ids должен быть списком целых чисел через запятую')})
            units = units.filter(id__in=requested_ids)

        unit_ids = list(units.values_list('id', flat=True))

        from .utils import get_pricing_availability_by_unit
        return Response(get_pricing_availability_by_unit(unit_ids, start_date, end_date))

    @action(detail=True, methods=['post'])
    def record_manual_payment(self, request, pk=None):
        """
        Зафиксировать дополнительную оффлайн-оплату по брони — например,
        доплату остатка после внесённой предоплаты (или после брони вовсе
        без оплаты). amount не обязателен — по умолчанию весь текущий
        остаток (amount_due).

        source=channel — недоступно (см. assert_booking_editable): деньги
        по такой брони идут через канал продаж, а не напрямую владельцу,
        отмечать их здесь нечего.
        """
        booking = self.get_object()
        assert_booking_editable(booking)
        serializer = RecordManualPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from payments.services import record_additional_manual_payment
        from payments.serializers import PaymentSerializer
        payment = record_additional_manual_payment(booking, amount=serializer.validated_data.get('amount'))
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=RecordManualRefundSerializer, responses={200: BookingSerializer})
    @action(detail=True, methods=['post'])
    def record_manual_refund(self, request, pk=None):
        """
        Зафиксировать возврат гостю по деньгам, полученным владельцем
        напрямую (payment_type=manual) — только пометка для отчётности,
        реальных денег система не переводит (владелец возвращает сам,
        наличными/переводом). amount не обязателен — по умолчанию сумма из
        cancellation_preview.owner_settlement_amount (получено напрямую
        минус штраф по правилам аннуляции тарифа); можно передать 0
        (ничего не возвращать) или любую сумму вплоть до всей полученной —
        см. bookings.services.record_manual_refund.

        Один и тот же эндпоинт используется и шагом возврата при отмене
        брони, и отдельной кнопкой «оформить возврат» на странице брони вне
        отмены — at_cancellation различает их: True снэпшотит amount в
        manual_refund_amount_at_cancellation (только для возврата в рамках
        аннуляции), False (по умолчанию) это поле не трогает.

        source=channel — недоступно (см. assert_booking_editable): деньги
        владелец гостю напрямую не возвращает, это дело канала продаж.
        """
        booking = self.get_object()
        assert_booking_editable(booking)
        serializer = RecordManualRefundSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from .services import record_manual_refund
        record_manual_refund(
            booking,
            amount=serializer.validated_data.get('amount'),
            at_cancellation=serializer.validated_data.get('at_cancellation', False),
        )
        booking.refresh_from_db()
        return Response(BookingSerializer(booking, context={'request': request}).data)