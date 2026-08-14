# hotels/views.py

from django.db.models import Q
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
            queryset = Hotel.objects.filter(user=owner) if owner else Hotel.objects.none()
        else:
            queryset = user.get_accessible_hotels()
        # Тот же дефолт, что у UnitViewSet.get_queryset — заархивированный
        # отель не должен засорять обычный список (нет отдельной страницы
        # "архив"), но прямой доступ по id должен продолжать работать (в
        # частности — чтобы его можно было разархивировать).
        if self.action == 'list' and 'is_active' not in self.request.query_params:
            queryset = queryset.filter(is_active=True)
        return queryset

    def perform_create(self, serializer):
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        # Заархивированные отели — не текущий инвентарь, не должны занимать
        # место в лимите тарифа (см. тот же принцип для юнитов).
        hotel_count = Hotel.objects.filter(user=user, is_active=True).count()
        if hotel_count >= tariff.max_hotels:
            raise ValidationError({
                'detail': _('Вы достигли лимита отелей по вашему тарифу "%(name)s". Максимум: %(max)s отелей.') % {
                    'name': tariff.name, 'max': tariff.max_hotels,
                }
            })

        serializer.save(user=user)

    def perform_update(self, serializer):
        was_active = serializer.instance.is_active
        is_reactivating = not was_active and serializer.validated_data.get('is_active') is True
        units_to_restore = []

        if is_reactivating:
            from units.models import Unit
            hotel = serializer.instance
            user = hotel.user
            tariff = user.tariff
            # Все юниты, которые архивировались ВМЕСТЕ с этим отелем и до сих
            # пор числятся за ним — восстановятся каскадно ниже. Юниты, которые
            # успели индивидуально разархивировать с переносом в ДРУГОЙ отель
            # (см. UnitViewSet.perform_update), сюда уже не попадают — их
            # hotel_id больше не указывает на этот отель.
            units_to_restore = list(hotel.units.filter(is_active=False))

            if tariff:
                hotel_count = Hotel.objects.filter(user=user, is_active=True).count()
                if hotel_count >= tariff.max_hotels:
                    raise ValidationError({
                        'detail': _('Нельзя разархивировать отель — достигнут лимит отелей по вашему '
                                    'тарифу "%(name)s". Максимум: %(max)s.') % {
                            'name': tariff.name, 'max': tariff.max_hotels,
                        }
                    })
                unit_count = Unit.objects.filter(Q(hotel__user=user) | Q(owner=user), is_active=True).count()
                if unit_count + len(units_to_restore) > tariff.max_units:
                    raise ValidationError({
                        'detail': _('Нельзя разархивировать отель — вместе с ним восстановится '
                                    '%(n)s юнит(ов), а это превысит лимит бронируемых единиц по '
                                    'вашему тарифу "%(name)s" (максимум: %(max)s).') % {
                            'n': len(units_to_restore), 'name': tariff.name, 'max': tariff.max_units,
                        }
                    })

        instance = serializer.save()

        if is_reactivating:
            # Категорию НЕ трогаем — в отличие от переноса юнита в другой
            # отель, здесь юнит возвращается в тот же самый отель, старая
            # категория остаётся валидной.
            for unit in units_to_restore:
                unit.is_active = True
                unit.save(update_fields=['is_active'])

    def perform_destroy(self, instance):
        # Удаление отеля теперь всегда означает архивирование (is_active=false)
        # его самого и каскадно всех его юнитов — реального DELETE больше нет:
        # юниты (даже без единой брони) могут понадобиться истории на будущее,
        # а разбираться на лету, у каких из них уже есть брони, а у каких ещё
        # нет, не имеет смысла — архивирование безопасно в любом случае.
        instance.is_active = False
        instance.save(update_fields=['is_active'])
        for unit in instance.units.filter(is_active=True):
            unit.is_active = False
            unit.save(update_fields=['is_active'])
            unit.uploads.all().delete()
