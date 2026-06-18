from rest_framework import serializers
from django.contrib.auth import authenticate
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from .models import User, Tariff, Transaction
from .utils import get_user_attempts, reset_attempts


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'phone', 'company_name', 'tariff', 'balance', 'created_at']
        read_only_fields = ['id', 'balance', 'created_at']


class TariffSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tariff
        fields = '__all__'


class TransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transaction
        fields = ['id', 'user', 'amount', 'transaction_type', 'description', 'created_at']
        read_only_fields = ['id', 'created_at']


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Кастомный сериализатор для получения токенов с поддержкой django-axes
    """

    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')
        request = self.context.get('request')

        # 1. Проверяем, не заблокирован ли пользователь
        attempts = get_user_attempts(request, username)
        if attempts >= 5:
            raise ValidationError({
                'detail': 'Учётная запись заблокирована. Попробуйте позже.'
            })

        # 2. Пытаемся аутентифицировать (axes сам логирует неудачные попытки)
        user = authenticate(
            request=request,
            username=username,
            password=password
        )

        # 3. Если аутентификация не удалась
        if not user:
            # Получаем актуальное количество попыток (axes уже увеличил счётчик)
            new_attempts = get_user_attempts(request, username)
            remaining = 5 - new_attempts

            if remaining > 0:
                raise ValidationError({
                    'detail': f'Неверное имя пользователя или пароль. Осталось попыток: {remaining}'
                })
            else:
                raise ValidationError({
                    'detail': 'Учётная запись заблокирована после 5 неудачных попыток. Попробуйте позже.'
                })

        # 4. Успешный вход — сбрасываем счётчик
        reset_attempts(request, username)

        return super().validate(attrs)