from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from .models import Hotel, Room, RoomPrice
from .serializers import HotelSerializer, RoomSerializer, RoomPriceSerializer
from core.permissions import IsOwnerOrReadOnly, IsHotelOwner
from accounts.models import Tariff


class HotelViewSet(viewsets.ModelViewSet):
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]

    def get_queryset(self):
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
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly, IsHotelOwner]

    def get_queryset(self):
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
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]

    def get_queryset(self):
        return RoomPrice.objects.filter(room__hotel__user=self.request.user)