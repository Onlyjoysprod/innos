from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from core.permissions import IsOwnerOrReadOnly
from .models import Apartment, ApartmentPrice
from .serializers import ApartmentSerializer, ApartmentPriceSerializer
from accounts.models import Tariff


class ApartmentViewSet(viewsets.ModelViewSet):
    queryset = Apartment.objects.none()
    serializer_class = ApartmentSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]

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


class ApartmentPriceViewSet(viewsets.ModelViewSet):
    queryset = ApartmentPrice.objects.none()
    serializer_class = ApartmentPriceSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly]

    def get_queryset(self):
        if self.request.user.is_superuser:
            return ApartmentPrice.objects.all()
        return ApartmentPrice.objects.filter(apartment__user=self.request.user)