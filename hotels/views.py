from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from .models import Hotel, Room, Service, RoomService
from .serializers import (
    HotelSerializer, RoomSerializer,
    ServiceSerializer, RoomServiceSerializer
)
from accounts.models import Tariff


class HotelViewSet(viewsets.ModelViewSet):
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Hotel.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        tariff = user.tariff

        # Проверяем, есть ли у пользователя тариф
        if not tariff:
            raise ValidationError({
                'detail': 'У вас нет активного тарифа. Обратитесь к администратору.'
            })

        # Проверяем лимит отелей
        hotel_count = Hotel.objects.filter(user=user).count()
        if hotel_count >= tariff.max_hotels:
            raise ValidationError({
                'detail': f'Вы достигли лимита отелей по вашему тарифу "{tariff.name}". Максимум: {tariff.max_hotels} отелей.'
            })

        serializer.save(user=user)

    def perform_update(self, serializer):
        # При обновлении проверяем, что отель принадлежит пользователю
        hotel = self.get_object()
        if hotel.user != self.request.user:
            raise ValidationError({
                'detail': 'Вы не можете редактировать этот отель'
            })

        serializer.save()


class RoomViewSet(viewsets.ModelViewSet):
    queryset = Room.objects.none()
    serializer_class = RoomSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Room.objects.filter(hotel__user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        hotel = serializer.validated_data.get('hotel')
        tariff = user.tariff

        # Проверяем, что отель принадлежит пользователю
        if hotel.user != user:
            raise ValidationError({
                'detail': 'Этот отель не принадлежит вам.'
            })

        # Проверяем лимит номеров
        if tariff:
            room_count = Room.objects.filter(hotel__user=user).count()
            if room_count >= tariff.max_rooms:
                raise ValidationError({
                    'detail': f'Вы достигли лимита номеров по вашему тарифу "{tariff.name}". Максимум: {tariff.max_rooms} номеров.'
                })

        serializer.save()


class ServiceViewSet(viewsets.ModelViewSet):
    queryset = Service.objects.none()
    serializer_class = ServiceSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Service.objects.filter(hotel__user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        hotel = serializer.validated_data.get('hotel')
        tariff = user.tariff

        # Проверяем, что отель принадлежит пользователю
        if hotel.user != user:
            raise ValidationError({
                'detail': 'Этот отель не принадлежит вам.'
            })

        # Проверяем лимит услуг
        if tariff:
            service_count = Service.objects.filter(hotel__user=user).count()
            if service_count >= tariff.max_services:
                raise ValidationError({
                    'detail': f'Вы достигли лимита услуг по вашему тарифу "{tariff.name}". Максимум: {tariff.max_services} услуг.'
                })

        serializer.save()


class RoomServiceViewSet(viewsets.ModelViewSet):
    queryset = RoomService.objects.none()
    serializer_class = RoomServiceSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return RoomService.objects.filter(
            room__hotel__user=self.request.user
        )

    def perform_create(self, serializer):
        user = self.request.user
        room = serializer.validated_data.get('room')

        # Проверяем, что номер принадлежит пользователю
        if room.hotel.user != user:
            raise ValidationError({
                'detail': 'Этот номер не принадлежит вам.'
            })

        serializer.save()