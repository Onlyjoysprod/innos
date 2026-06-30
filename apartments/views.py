# apartments/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from core.permissions import IsOwnerOrReadOnly
from .models import Apartment, ApartmentPrice, ApartmentService
from .serializers import ApartmentSerializer, ApartmentPriceSerializer, ApartmentServiceSerializer
from .filters_api import ApartmentFilter
from accounts.models import Tariff
from services.models import Service
from uploads.serializers import UploadSerializer


class ApartmentViewSet(viewsets.ModelViewSet):
    queryset = Apartment.objects.none()
    serializer_class = ApartmentSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ApartmentFilter

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Apartment.objects.all()
        return Apartment.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        user = self.request.user
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': 'У вас нет активного тарифа. Обратитесь к администратору.'
            })

        apartment_count = Apartment.objects.filter(user=user).count()
        if apartment_count >= tariff.max_apartments:
            raise ValidationError({
                'detail': f'Вы достигли лимита апартаментов по вашему тарифу "{tariff.name}". Максимум: {tariff.max_apartments} апартаментов.'
            })

        serializer.save(user=user)

    @action(detail=True, methods=['get'])
    def media(self, request, pk=None):
        """Получить все медиа апартаментов"""
        apartment = self.get_object()
        media = apartment.uploads.all()
        serializer = UploadSerializer(media, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def add_service(self, request, pk=None):
        """Добавить услугу(и) к апартаментам"""
        apartment = self.get_object()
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
            if ApartmentService.objects.filter(apartment=apartment, service=service).exists():
                existing_services.append(service.id)
            else:
                new_services.append(service)

        if existing_services:
            return Response({
                'detail': f'Услуги с ID {existing_services} уже добавлены к этим апартаментам',
                'already_exists': existing_services,
                'duplicate_ids': existing_services
            }, status=status.HTTP_409_CONFLICT)

        created = []
        for service in new_services:
            apartment_service = ApartmentService.objects.create(
                apartment=apartment,
                service=service,
                is_available=is_available
            )
            created.append(apartment_service)

        serializer = ApartmentServiceSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'])
    def remove_service(self, request, pk=None):
        """Удалить услугу(и) из апартаментов"""
        apartment = self.get_object()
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
                apartment_service = ApartmentService.objects.get(apartment=apartment, service_id=service_id)
                existing.append(apartment_service)
            except ApartmentService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': f'Услуги с ID {not_found} не найдены в этих апартаментах',
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        deleted = []
        for apartment_service in existing:
            apartment_service.delete()
            deleted.append(apartment_service.service.id)

        return Response({
            'deleted': deleted
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['patch'])
    def update_service(self, request, pk=None):
        """Обновить доступность услуги(г) в апартаментах"""
        apartment = self.get_object()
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
                apartment_service = ApartmentService.objects.get(apartment=apartment, service_id=service_id)
                existing.append(apartment_service)
            except ApartmentService.DoesNotExist:
                not_found.append(service_id)

        if not_found:
            return Response({
                'detail': f'Услуги с ID {not_found} не найдены в этих апартаментах',
                'not_found': not_found
            }, status=status.HTTP_404_NOT_FOUND)

        updated = []
        for apartment_service in existing:
            apartment_service.is_available = is_available
            apartment_service.save()
            updated.append({
                'id': apartment_service.id,
                'service': apartment_service.service.id,
                'service_name': apartment_service.service.name,
                'is_available': apartment_service.is_available
            })

        return Response({
            'updated': updated
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'])
    def services(self, request, pk=None):
        """Получить все услуги апартаментов"""
        apartment = self.get_object()
        services = apartment.apartment_services.all()
        serializer = ApartmentServiceSerializer(services, many=True)
        return Response(serializer.data)


class ApartmentPriceViewSet(viewsets.ModelViewSet):
    queryset = ApartmentPrice.objects.none()
    serializer_class = ApartmentPriceSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        if self.request.user.is_superuser:
            return ApartmentPrice.objects.all()
        return ApartmentPrice.objects.filter(apartment__user=self.request.user)