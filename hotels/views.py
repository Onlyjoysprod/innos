# hotels/views.py

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from .models import Hotel
from .serializers import HotelSerializer
from .filters_api import HotelFilter
from core.permissions import HasActiveSubscription, IsAccountOwner
from uploads.mixins import UploadMixin


class HotelViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'hotel'
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    # Создание/изменение/удаление отеля — только владелец, не менеджер;
    # чтение доступно обоим (IsAccountOwner пропускает SAFE_METHODS).
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filter_backends = [DjangoFilterBackend]
    filterset_class = HotelFilter

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Hotel.objects.all()
        return Hotel.objects.filter(user=self.request.user.effective_owner)

    def perform_create(self, serializer):
        user = self.request.user.effective_owner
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
