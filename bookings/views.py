# bookings/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from django.db.models import Q
from .models import Guest, Booking, BookingGuest, BookingService
from .serializers import (
    GuestSerializer, BookingSerializer,
    BookingGuestSerializer, BookingServiceSerializer
)
from core.permissions import IsOwnerOrReadOnly
from services.models import Service


class GuestViewSet(viewsets.ModelViewSet):
    """API для управления гостями"""
    queryset = Guest.objects.none()  # Добавляем пустой queryset
    serializer_class = GuestSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """Возвращает гостей, связанных с бронированиями текущего пользователя"""
        user = self.request.user
        if user.is_superuser:
            return Guest.objects.all()

        return Guest.objects.filter(
            booking_guests__booking__room__hotel__user=user
        ).distinct()

    def perform_create(self, serializer):
        """Создание гостя (без привязки к бронированию)"""
        serializer.save()


class BookingViewSet(viewsets.ModelViewSet):
    """API для управления бронированиями"""
    queryset = Booking.objects.none()  # Добавляем пустой queryset
    serializer_class = BookingSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]

    def get_queryset(self):
        """Возвращает бронирования текущего пользователя (владельца отеля)"""
        user = self.request.user
        if user.is_superuser:
            return Booking.objects.all()

        return Booking.objects.filter(
            Q(room__hotel__user=user) |
            Q(apartment__user=user)
        ).distinct()

    def perform_create(self, serializer):
        """Создание бронирования"""
        # Проверяем, что пользователь является владельцем объекта
        room = serializer.validated_data.get('room')
        apartment = serializer.validated_data.get('apartment')

        if room and room.hotel.user != self.request.user:
            raise ValidationError({
                'detail': 'Вы не можете бронировать номер в этом отеле'
            })
        if apartment and apartment.user != self.request.user:
            raise ValidationError({
                'detail': 'Вы не можете бронировать эти апартаменты'
            })

        serializer.save()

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

        try:
            guest = Guest.objects.get(id=guest_id)
        except Guest.DoesNotExist:
            raise ValidationError({
                'detail': 'Гость не найден'
            })

        # Проверяем, что гость уже не добавлен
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

        # Не даём удалить основного гостя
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
            service = Service.objects.get(id=service_id)
        except Service.DoesNotExist:
            raise ValidationError({
                'detail': 'Услуга не найдена'
            })

        # Проверяем, что услуга уже не добавлена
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

        # Пересчитываем общую цену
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

        # Пересчитываем общую цену
        booking.save()

        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Подтвердить бронирование"""
        booking = self.get_object()
        booking.status = 'confirmed'
        booking.save()
        return Response({'status': 'confirmed'})

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Отменить бронирование"""
        booking = self.get_object()
        booking.status = 'canceled'
        booking.save()
        return Response({'status': 'canceled'})