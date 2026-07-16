# hotels/views.py

from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from .models import Hotel
from .serializers import HotelSerializer
from .filters_api import HotelFilter
from core.permissions import HasActiveSubscription, IsAccountOwner, resolve_owner_for_write, get_effective_owner
from uploads.mixins import UploadMixin


class HotelViewSet(UploadMixin, viewsets.ModelViewSet):
    upload_relation_field = 'hotel'
    queryset = Hotel.objects.none()
    serializer_class = HotelSerializer
    # Создание/изменение/удаление отеля — только владелец, не менеджер;
    # чтение доступно обоим (IsAccountOwner пропускает SAFE_METHODS).
    permission_classes = [IsAuthenticated, HasActiveSubscription, IsAccountOwner]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = HotelFilter
    ordering_fields = ['name', 'star_rating', 'created_at']

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Hotel.objects.filter(user=owner) if owner else Hotel.objects.none()
        return user.get_accessible_hotels()

    def perform_create(self, serializer):
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        hotel_count = Hotel.objects.filter(user=user).count()
        if hotel_count >= tariff.max_hotels:
            raise ValidationError({
                'detail': _('Вы достигли лимита отелей по вашему тарифу "%(name)s". Максимум: %(max)s отелей.') % {
                    'name': tariff.name, 'max': tariff.max_hotels,
                }
            })

        serializer.save(user=user)
