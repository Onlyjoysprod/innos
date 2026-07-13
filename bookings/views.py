# bookings/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from .models import Guest, Booking, BookingGuest, BookingService
from .serializers import (
    GuestSerializer, BookingSerializer,
    BookingGuestSerializer, BookingServiceSerializer, RecordManualPaymentSerializer,
)
from .filters_api import BookingFilter
from .notifications import (
    notify_guest_booking_created, notify_guest_booking_confirmed, notify_guest_booking_canceled,
    notify_owner_booking_created, notify_owner_booking_confirmed, notify_owner_booking_canceled,
)
from core.permissions import IsOwnerOrReadOnly, HasActiveSubscription
from services.models import Service


class GuestViewSet(viewsets.ModelViewSet):
    queryset = Guest.objects.none()
    serializer_class = GuestSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend]

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return Guest.objects.all()
        # created_by хранит владельца аккаунта (а не то, кто именно из
        # команды нажал "создать"), поэтому гостей, добавленных менеджером,
        # видит весь аккаунт — и владелец, и другие менеджеры.
        return Guest.objects.filter(created_by=user.effective_owner)

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user.effective_owner)


class BookingViewSet(viewsets.ModelViewSet):
    queryset = Booking.objects.none()
    serializer_class = BookingSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend]
    filterset_class = BookingFilter

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return Booking.objects.all()
        return Booking.objects.filter(unit__in=user.get_accessible_units()).distinct()

    def perform_create(self, serializer):
        """Создание бронирования"""
        unit = serializer.validated_data.get('unit')
        user = self.request.user

        if unit and unit not in user.get_accessible_units():
            raise ValidationError({
                'detail': 'Вы не можете бронировать эту единицу'
            })

        # payment_type читаем до save() — BookingSerializer.create() выкидывает
        # его из validated_data перед вызовом Booking.objects.create()
        payment_type = serializer.validated_data.get('payment_type', 'full')
        booking = serializer.save()

        if booking.is_manual:
            from payments.services import record_manual_booking_payment
            record_manual_booking_payment(booking, payment_type=payment_type)

        notify_guest_booking_created(booking)
        notify_owner_booking_created(booking)

    @action(detail=True, methods=['post'])
    def add_guest(self, request, pk=None):
        """Добавить гостя к бронированию"""
        booking = self.get_object()
        guest_id = request.data.get('guest_id')
        is_main = request.data.get('is_main', False)

        if not guest_id:
            raise ValidationError({
                'detail': 'Необходимо указать guest_id'
            })

        guest_qs = Guest.objects.all() if request.user.is_superuser else Guest.objects.filter(
            created_by=request.user.effective_owner
        )
        try:
            guest = guest_qs.get(id=guest_id)
        except Guest.DoesNotExist:
            raise ValidationError({
                'detail': 'Гость не найден или не принадлежит вам'
            })

        if BookingGuest.objects.filter(booking=booking, guest=guest).exists():
            raise ValidationError({
                'detail': 'Гость уже добавлен к этому бронированию'
            })

        booking_guest = BookingGuest.objects.create(
            booking=booking,
            guest=guest,
            is_main=is_main
        )

        serializer = BookingGuestSerializer(booking_guest)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def remove_guest(self, request, pk=None):
        """Удалить гостя из бронирования"""
        booking = self.get_object()
        guest_id = request.data.get('guest_id')

        if not guest_id:
            raise ValidationError({
                'detail': 'Необходимо указать guest_id'
            })

        try:
            booking_guest = BookingGuest.objects.get(
                booking=booking,
                guest_id=guest_id
            )
        except BookingGuest.DoesNotExist:
            raise ValidationError({
                'detail': 'Гость не найден в этом бронировании'
            })

        if booking_guest.is_main:
            raise ValidationError({
                'detail': 'Нельзя удалить основного гостя'
            })

        booking_guest.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def add_service(self, request, pk=None):
        """Добавить услугу к бронированию"""
        booking = self.get_object()
        service_id = request.data.get('service_id')
        quantity = request.data.get('quantity', 1)

        if not service_id:
            raise ValidationError({
                'detail': 'Необходимо указать service_id'
            })

        try:
            service = Service.objects.get(id=service_id, user=request.user.effective_owner)
        except Service.DoesNotExist:
            raise ValidationError({
                'detail': 'Услуга не найдена или не принадлежит вам'
            })

        if BookingService.objects.filter(booking=booking, service=service).exists():
            raise ValidationError({
                'detail': 'Услуга уже добавлена к этому бронированию'
            })

        booking_service = BookingService.objects.create(
            booking=booking,
            service=service,
            quantity=quantity,
            price_at_booking=service.price
        )

        booking.save()

        serializer = BookingServiceSerializer(booking_service)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def remove_service(self, request, pk=None):
        """Удалить услугу из бронирования"""
        booking = self.get_object()
        service_id = request.data.get('service_id')

        if not service_id:
            raise ValidationError({
                'detail': 'Необходимо указать service_id'
            })

        try:
            booking_service = BookingService.objects.get(
                booking=booking,
                service_id=service_id
            )
        except BookingService.DoesNotExist:
            raise ValidationError({
                'detail': 'Услуга не найдена в этом бронировании'
            })

        booking_service.delete()
        booking.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Подтвердить бронирование"""
        booking = self.get_object()
        booking.status = 'confirmed'
        booking.save()
        notify_guest_booking_confirmed(booking)
        notify_owner_booking_confirmed(booking)
        return Response({'status': 'confirmed'})

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Отменить бронирование"""
        booking = self.get_object()
        booking.status = 'canceled'
        booking.save()
        notify_guest_booking_canceled(booking)
        notify_owner_booking_canceled(booking)
        return Response({'status': 'canceled'})

    @action(detail=True, methods=['post'])
    def record_manual_payment(self, request, pk=None):
        """
        Зафиксировать дополнительную оффлайн-оплату по брони — например,
        доплату остатка после внесённой предоплаты (или после брони вовсе
        без оплаты). amount не обязателен — по умолчанию весь текущий
        остаток (amount_due).
        """
        booking = self.get_object()
        serializer = RecordManualPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from payments.services import record_additional_manual_payment
        from payments.serializers import PaymentSerializer
        payment = record_additional_manual_payment(booking, amount=serializer.validated_data.get('amount'))
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)