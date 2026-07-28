from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from core.pagination import ConfigurablePageSizePagination
from core.permissions import IsOwnerOrReadOnly, HasActiveSubscription, resolve_owner_for_write, get_effective_owner
from .models import Service
from .serializers import ServiceSerializer
from accounts.models import Tariff


class ServiceViewSet(viewsets.ModelViewSet):
    queryset = Service.objects.none()
    serializer_class = ServiceSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly, HasActiveSubscription]
    pagination_class = ConfigurablePageSizePagination

    def get_queryset(self):
        if self.request.user.is_superuser:
            owner = get_effective_owner(self.request)
            return Service.objects.filter(user=owner) if owner else Service.objects.none()
        return Service.objects.filter(user=self.request.user.effective_owner)

    def perform_create(self, serializer):
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        # Проверяем лимит услуг по тарифу
        service_count = Service.objects.filter(user=user).count()
        if service_count >= tariff.max_services:
            raise ValidationError({
                'detail': _('Вы достигли лимита услуг по вашему тарифу "%(name)s". Максимум: %(max)s услуг.') % {
                    'name': tariff.name, 'max': tariff.max_services,
                }
            })

        serializer.save(user=user)