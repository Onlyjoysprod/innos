# accounts/views.py

from django.core.mail import send_mail
from django.conf import settings
from rest_framework import viewsets, status, generics, permissions
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.throttling import AnonRateThrottle
from .throttles import RegisterThrottle
from django.contrib.auth import get_user_model
from .models import Tariff, Transaction, EmailConfirmation
from .serializers import (
    UserSerializer, TariffSerializer, TransactionSerializer,
    RegisterSerializer, UserProfileUpdateSerializer, ChangePasswordSerializer
)
import uuid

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

    @action(detail=False, methods=['put', 'patch'], url_path='me/update')
    def update_profile(self, request):
        """
        Обновление профиля текущего пользователя
        """
        user = request.user
        serializer = UserProfileUpdateSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @action(detail=False, methods=['post'], url_path='me/change-password')
    def change_password(self, request):
        """
        Смена пароля текущего пользователя
        """
        user = request.user
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        if not user.check_password(serializer.validated_data['old_password']):
            raise ValidationError({"old_password": "Неверный текущий пароль"})

        user.set_password(serializer.validated_data['new_password'])
        user.save()

        return Response({"detail": "Пароль успешно изменён"})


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


class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    throttle_classes = [RegisterThrottle]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        # Создаём токен подтверждения
        confirmation = EmailConfirmation.objects.create(user=user)

        # Формируем ссылку для фронта
        # confirm_url = f"{settings.FRONTEND_URL}/confirm-email/{confirmation.token}/"
        # Если нет фронта, можно ссылку на API:
        confirm_url = f"{settings.BASE_URL}/api/confirm-email/{confirmation.token}/"

        # Отправляем письмо
        send_mail(
            subject='Подтверждение регистрации',
            message=f'Перейдите по ссылке для подтверждения email: {confirm_url}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=True,
            html_message=f'<p>Перейдите по ссылке для подтверждения email:</p><p><a href="{confirm_url}">{confirm_url}</a></p>'
        )

        print(f"🔗 Ссылка для подтверждения: {confirm_url}")

        return Response({
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'message': 'Регистрация успешна. На вашу почту отправлена ссылка для подтверждения.'
        }, status=status.HTTP_201_CREATED)


class ConfirmEmailView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, token):
        try:
            confirmation = EmailConfirmation.objects.get(token=token, confirmed=False)
        except EmailConfirmation.DoesNotExist:
            return Response({'detail': 'Ссылка недействительна или уже использована'}, status=404)

        if confirmation.is_expired():
            return Response({'detail': 'Срок действия ссылки истёк'}, status=400)

        # Подтверждаем
        confirmation.confirmed = True
        confirmation.save()
        user = confirmation.user
        user.is_active = True
        user.save()

        return Response({'detail': 'Email успешно подтверждён'}, status=200)
