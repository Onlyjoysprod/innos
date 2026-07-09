# hotels/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from datetime import datetime, timedelta
from django.db.models import Q
from .models import Hotel, Room, RoomPrice, RoomService
from .serializers import HotelSerializer, RoomSerializer, RoomPriceSerializer, RoomServiceSerializer
from .filters_api import HotelFilter, RoomFilter
from core.permissions import HasActiveSubscription
from accounts.models import Tariff
from services.models import Service
from bookings.models import Booking
from uploads.serializers import UploadSerializer
from uploads.mixins import UploadMixin

class HotelViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'hotel'
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend]
    filterset_class = HotelFilter

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Hotel.objects.all()
        return Hotel.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': 'У вас нет активного тарифа. Обратитесь к администратору.'
            })

        hotel_count = Hotel.objects.filter(user=user).count()
        if hotel_count >= tariff.max_hotels:
            raise ValidationError({
                'detail': f'Вы достигли лимита отелей по вашему тарифу "{tariff.name}". Максимум: {tariff.max_hotels} отелей.'
            })

        serializer.save(user=user)

    # @action(detail=True, methods=['get'])
    # def media(self, request, pk=None):
    #     """Получить все медиа отеля"""
    #     hotel = self.get_object()
    #     media = hotel.uploads.all()
    #     serializer = UploadSerializer(media, many=True)
    #     return Response(serializer.data)


class RoomViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'room'
    queryset = Room.objects.none()
    serializer_class = RoomSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend]
    filterset_class = RoomFilter

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Room.objects.all()
        return Room.objects.filter(hotel__user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        hotel = serializer.validated_data.get('hotel')
        tariff = user.tariff

        if hotel.user != user:
            raise ValidationError({'detail': 'Этот отель не принадлежит вам'})

        if tariff:
            room_count = Room.objects.filter(hotel__user=user).count()
            if room_count >= tariff.max_rooms:
                raise ValidationError({
                    'detail': f'Вы достигли лимита номеров по вашему тарифу "{tariff.name}". Максимум: {tariff.max_rooms} номеров.'
                })

        serializer.save()

    # @action(detail=True, methods=['get'])
    # def media(self, request, pk=None):
    #     """Получить все медиа номера"""
    #     room = self.get_object()
    #     media = room.media_files.all()
    #     serializer = UploadSerializer(media, many=True)
    #     return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def add_service(self, request, pk=None):
        """Добавить услугу(и) к номеру"""
        room = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available', True)

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': 'service_ids должен быть числом или списком'})

        if not service_ids:
            raise ValidationError({'detail': 'Необходимо указать service_ids'})

        services = Service.objects.filter(id__in=service_ids, user=request.user)
        if len(services) != len(service_ids):
            found_ids = [s.id for s in services]
            missing = [sid for sid in service_ids if sid not in found_ids]
            raise ValidationError({
                'detail': f'Услуги с ID {missing} не найдены или не принадлежат вам'
            })

        existing_services = []
        new_services = []

        for service in services:
            if RoomService.objects.filter(room=room, service=service).exists():
                existing_services.append(service.id)
            else:
                new_services.append(service)

        if existing_services:
            return Response({
                'detail': f'Услуги с ID {existing_services} уже добавлены к этому номеру',
                'already_exists': existing_services,
                'duplicate_ids': existing_services
            }, status=status.HTTP_409_CONFLICT)

        created = []
        for service in new_services:
            room_service = RoomService.objects.create(
                room=room,
                service=service,
                is_available=is_available
            )
            created.append(room_service)

        serializer = RoomServiceSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'])
    def remove_service(self, request, pk=None):
        """Удалить услугу(и) из номера"""
        room = self.get_object()
        service_ids = request.data.get('service_ids', [])

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': 'service_ids должен быть числом или списком'})

        if not service_ids:
            raise ValidationError({'detail': 'Необходимо указать service_ids'})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                room_service = RoomService.objects.get(room=room, service_id=service_id)
                existing.append(room_service)
            except RoomService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': f'Услуги с ID {not_found} не найдены в этом номере',
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        deleted = []
        for room_service in existing:
            room_service.delete()
            deleted.append(room_service.service.id)

        return Response({
            'deleted': deleted
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['patch'])
    def update_service(self, request, pk=None):
        """Обновить доступность услуги(г) в номере"""
        room = self.get_object()
        service_ids = request.data.get('service_ids', [])
        is_available = request.data.get('is_available')

        if isinstance(service_ids, int):
            service_ids = [service_ids]
        elif not isinstance(service_ids, list):
            raise ValidationError({'detail': 'service_ids должен быть числом или списком'})

        if not service_ids:
            raise ValidationError({'detail': 'Необходимо указать service_ids'})
        if is_available is None:
            raise ValidationError({'detail': 'Необходимо указать is_available'})

        existing = []
        not_found = []

        for service_id in service_ids:
            try:
                room_service = RoomService.objects.get(room=room, service_id=service_id)
                existing.append(room_service)
            except RoomService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': f'Услуги с ID {not_found} не найдены в этом номере',
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        updated = []
        for room_service in existing:
            room_service.is_available = is_available
            room_service.save()
            updated.append({
                'id': room_service.id,
                'service': room_service.service.id,
                'service_name': room_service.service.name,
                'is_available': room_service.is_available
            })

        return Response({
            'updated': updated
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'])
    def services(self, request, pk=None):
        """Получить все услуги номера"""
        room = self.get_object()
        services = room.room_services.all()
        serializer = RoomServiceSerializer(services, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def availability(self, request, pk=None):
        """
        Получить доступность номера на заданный период.
        Параметры: start_date, end_date (YYYY-MM-DD)
        Возвращает: { "2026-07-01": true, "2026-07-02": false, ... }
        """
        room = self.get_object()
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')

        if not start_date_str or not end_date_str:
            raise ValidationError({'detail': 'Необходимо указать start_date и end_date'})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': 'Неверный формат даты, используйте YYYY-MM-DD'})

        if end_date < start_date:
            raise ValidationError({'detail': 'end_date должен быть >= start_date'})

        # Получаем бронирования для этого номера, которые пересекаются с диапазоном
        # (исключаем отменённые)
        bookings = Booking.objects.filter(
            room=room,
            status__in=['pending', 'confirmed', 'completed'],
            check_in__lt=end_date,      # заезд раньше конца диапазона
            check_out__gt=start_date    # выезд позже начала диапазона
        )

        # Собираем множество занятых дней
        occupied_dates = set()
        for booking in bookings:
            day = booking.check_in
            while day < booking.check_out:   # check_out – день выезда, номер свободен
                if start_date <= day < end_date:
                    occupied_dates.add(day)
                day += timedelta(days=1)

        # Формируем ответ
        result = {}
        current = start_date
        while current < end_date:
            result[current.isoformat()] = current not in occupied_dates
            current += timedelta(days=1)

        return Response(result)


class RoomPriceViewSet(viewsets.ModelViewSet):
    queryset = RoomPrice.objects.none()
    serializer_class = RoomPriceSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]

    def get_queryset(self):
        if self.request.user.is_superuser:
            return RoomPrice.objects.all()
        return RoomPrice.objects.filter(room__hotel__user=self.request.user)