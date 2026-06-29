# accounts/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.contrib.auth import get_user_model
from .models import Tariff, Transaction
from .serializers import UserSerializer, TariffSerializer, TransactionSerializer

User = get_user_model()


class UserViewSet(viewsets.ModelViewSet):
    """
    API для управления пользователями.
    Доступ к списку пользователей только у суперпользователя.
    Обычные пользователи могут видеть только себя.
    """
    queryset = User.objects.none()
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """
        Возвращает пользователей в зависимости от прав:
        - Суперпользователь → всех
        - Обычный пользователь → только себя
        """
        user = self.request.user
        if user.is_superuser:
            return User.objects.all()
        return User.objects.filter(id=user.id)

    def get_object(self):
        """
        Проверяет, что пользователь имеет доступ к запрашиваемому объекту
        """
        obj = super().get_object()
        user = self.request.user

        # Суперпользователь может видеть любого
        if user.is_superuser:
            return obj

        # Обычный пользователь может видеть только себя
        if obj.id != user.id:
            raise ValidationError({
                'detail': 'У вас нет прав для просмотра этого пользователя'
            })
        return obj

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def me(self, request):
        """
        Получить информацию о текущем пользователе
        """
        serializer = self.get_serializer(request.user)
        return Response(serializer.data)

    def perform_create(self, serializer):
        """
        Создание пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': 'Только администратор может создавать пользователей'
            })
        serializer.save()

    def perform_update(self, serializer):
        """
        Обновление пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': 'Только администратор может изменять пользователей'
            })
        serializer.save()

    def perform_destroy(self, instance):
        """
        Удаление пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': 'Только администратор может удалять пользователей'
            })
        instance.delete()


class TariffViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API для просмотра тарифов (только чтение)
    """
    queryset = Tariff.objects.filter(is_active=True)
    serializer_class = TariffSerializer
    permission_classes = [IsAuthenticated]


class TransactionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API для просмотра транзакций
    """
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """
        Возвращает транзакции в зависимости от прав:
        - Суперпользователь → все транзакции
        - Обычный пользователь → только свои
        """
        user = self.request.user
        if user.is_superuser:
            return Transaction.objects.all()
        return Transaction.objects.filter(user=user)