# sales_channels/views.py

from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from core.permissions import IsAccountOwner, resolve_owner_for_write, get_effective_owner
from .models import SalesChannel, ChannelConnection, UnitChannelMapping
from .serializers import SalesChannelSerializer, ChannelConnectionSerializer, UnitChannelMappingSerializer


class SalesChannelViewSet(viewsets.ReadOnlyModelViewSet):
    """Справочник доступных типов каналов продаж."""
    permission_classes = [IsAuthenticated]
    queryset = SalesChannel.objects.filter(is_active=True)
    serializer_class = SalesChannelSerializer


class ChannelConnectionViewSet(viewsets.ModelViewSet):
    """
    Подключение канала продаж — учётные данные и настройки аккаунта,
    поэтому доступно только владельцу, не менеджеру.
    """
    serializer_class = ChannelConnectionSerializer
    permission_classes = [IsAuthenticated, IsAccountOwner]

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return ChannelConnection.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return ChannelConnection.objects.filter(user=owner) if owner else ChannelConnection.objects.none()
        return ChannelConnection.objects.filter(user=user.effective_owner)

    def perform_create(self, serializer):
        """Лимит подключений — по тарифу владельца, та же схема, что и max_hotels/max_units (см. hotels/units views)."""
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        connection_count = ChannelConnection.objects.filter(user=user).count()
        if connection_count >= tariff.max_sales_channels:
            raise ValidationError({
                'detail': _(
                    'Вы достигли лимита подключений каналов продаж по вашему тарифу "%(name)s". '
                    'Максимум: %(max)s.'
                ) % {'name': tariff.name, 'max': tariff.max_sales_channels}
            })

        serializer.save(user=user)


class UnitChannelMappingViewSet(viewsets.ModelViewSet):
    """
    Привязка конкретных единиц к каналу — операционная настройка, доступна
    и менеджеру (в отличие от самого подключения канала с его ключами API).
    """
    serializer_class = UnitChannelMappingSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return UnitChannelMapping.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return UnitChannelMapping.objects.none()
            return UnitChannelMapping.objects.filter(connection__user=owner)
        return UnitChannelMapping.objects.filter(connection__user=user.effective_owner)
