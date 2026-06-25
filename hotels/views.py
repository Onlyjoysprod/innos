# hotels/views.py

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from .models import Hotel, Room, RoomPrice
from .serializers import HotelSerializer, RoomSerializer, RoomPriceSerializer
from .filters_api import HotelFilter, RoomFilter
from accounts.models import Tariff


class HotelViewSet(viewsets.ModelViewSet):
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    permission_classes = [IsAuthenticated]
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


class RoomViewSet(viewsets.ModelViewSet):
    queryset = Room.objects.none()
    serializer_class = RoomSerializer
    permission_classes = [IsAuthenticated]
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


class RoomPriceViewSet(viewsets.ModelViewSet):
    queryset = RoomPrice.objects.none()
    serializer_class = RoomPriceSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]

    def get_queryset(self):
        if self.request.user.is_superuser:
            return RoomPrice.objects.all()
        return RoomPrice.objects.filter(room__hotel__user=self.request.user)