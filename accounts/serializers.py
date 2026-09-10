from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from datetime import timedelta
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.conf import settings
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
from rest_framework_simplejwt.settings import api_settings as simplejwt_settings
from .models import (
    User, Tariff, TariffPlan, Transaction, MANAGER_NOTIFICATION_CATEGORIES,
    TariffAddon, TariffAddonPrice, UserTariffAddon,
)
from .utils import get_user_attempts, reset_attempts


class UserSerializer(serializers.ModelSerializer):
    is_subscription_active = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'last_name', 'email', 'phone', 'company_name', 'role', 'is_superuser', 'tariff',
            'subscription_expires_at', 'is_subscription_active', 'auto_renew',
            'avatar_url', 'balance', 'credit_enabled', 'public_key', 'created_at',
            'child_price_age_from', 'child_price_age_to',
            'legal_name', 'inn', 'ogrn', 'legal_address',
            'timezone', 'currency', 'language', 'check_in_time', 'check_out_time',
        ]
        read_only_fields = [
            'id', 'role', 'is_superuser', 'balance', 'credit_enabled', 'public_key', 'created_at',
            'subscription_expires_at',
            # Выбирается один раз при регистрации (RegisterSerializer) — дальше
            # неизменна, чтобы не разъезжались валюты уже созданных броней/тарифов.
            'currency',
        ]

    def get_is_subscription_active(self, obj) -> bool:
        return obj.has_active_subscription()

    def get_avatar_url(self, obj) -> str | None:
        return obj.avatar_url


class UserProfileUpdateSerializer(serializers.ModelSerializer):
    """Сериализатор для обновления профиля (только разрешённые поля)"""
    class Meta:
        model = User
        fields = [
            'first_name', 'last_name', 'email', 'phone', 'company_name', 'auto_renew',
            'child_price_age_from', 'child_price_age_to',
            'legal_name', 'inn', 'ogrn', 'legal_address',
            'timezone', 'language', 'check_in_time', 'check_out_time',
        ]
        extra_kwargs = {
            'email': {'required': False},
            # partial=True (см. UserViewSet.update_profile) — required=True не
            # заставляет прислать поле в каждом PATCH, но не даёт его обнулить,
            # если оно передано явно.
            'phone': {'required': True, 'allow_blank': False, 'allow_null': False},
            'company_name': {'required': True, 'allow_blank': False, 'allow_null': False},
        }

    def validate(self, data):
        from core.utils import validate_child_age_settings
        age_from = data.get('child_price_age_from', getattr(self.instance, 'child_price_age_from', None))
        age_to = data.get('child_price_age_to', getattr(self.instance, 'child_price_age_to', None))
        validate_child_age_settings(age_from, age_to)

        auto_renew = data.get('auto_renew', getattr(self.instance, 'auto_renew', False))
        tariff = getattr(self.instance, 'tariff', None)
        if auto_renew and tariff and tariff.is_trial:
            raise ValidationError({
                'auto_renew': _('Автопродление недоступно для пробного тарифа')
            })
        return data


class StaffCreateSerializer(serializers.ModelSerializer):
    """Создание менеджера владельцем — без самостоятельной регистрации/подтверждения email."""
    password = serializers.CharField(
        write_only=True, required=True, validators=[validate_password], style={'input_type': 'password'}
    )

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'password']

    def create(self, validated_data):
        from core.permissions import resolve_owner_for_write
        password = validated_data.pop('password')
        owner = resolve_owner_for_write(self.context['request'])
        manager = User(account_owner=owner, role='manager', is_active=True, **validated_data)
        manager.set_password(password)
        manager.save()
        return manager


class StaffSerializer(UserSerializer):
    """
    Менеджер — как видит его владелец в списке персонала: та же карточка,
    что и UserSerializer, плюс переключатель ограничения доступа и то, что
    ему сейчас разрешено (для отображения текущих грантов на фронте).
    """
    accessible_hotel_ids = serializers.SerializerMethodField()
    accessible_unit_ids = serializers.SerializerMethodField()
    manager_notification_categories = serializers.ListField(
        child=serializers.ChoiceField(choices=MANAGER_NOTIFICATION_CATEGORIES), required=False,
        help_text='Подмножество accounts.User.NOTIFICATION_CATEGORIES — какие категории уведомлений получает '
                   'этот менеджер.'
    )

    class Meta(UserSerializer.Meta):
        fields = UserSerializer.Meta.fields + [
            'restrict_to_assigned_locations', 'accessible_hotel_ids', 'accessible_unit_ids',
            'manager_notification_categories',
        ]

    def get_accessible_hotel_ids(self, obj) -> list[int]:
        return list(obj.get_accessible_hotels().values_list('id', flat=True))

    def get_accessible_unit_ids(self, obj) -> list[int]:
        return list(obj.get_accessible_units().values_list('id', flat=True))

    def validate_manager_notification_categories(self, value):
        allowed = set(User.NOTIFICATION_CATEGORIES)
        invalid = set(value) - allowed
        if invalid:
            raise ValidationError(
                _('Недопустимые категории: %(invalid)s. Разрешены только: %(allowed)s') % {
                    'invalid': sorted(invalid), 'allowed': sorted(allowed),
                }
            )
        return value


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True, style={'input_type': 'password'})
    new_password = serializers.CharField(required=True, validators=[validate_password], style={'input_type': 'password'})
    new_password_confirm = serializers.CharField(required=True, style={'input_type': 'password'})

    def validate(self, data):
        if data['new_password'] != data['new_password_confirm']:
            raise serializers.ValidationError({"new_password_confirm": _("Пароли не совпадают")})
        return data


class TariffAddonSerializer(serializers.ModelSerializer):
    class Meta:
        model = TariffAddon
        fields = ['id', 'name', 'description', 'is_active']


class TariffPlanSerializer(serializers.ModelSerializer):
    addons = TariffAddonSerializer(many=True, read_only=True)

    class Meta:
        model = TariffPlan
        fields = [
            'id', 'name', 'description', 'max_hotels', 'max_units', 'max_services',
            'max_managers', 'max_sales_channels', 'max_widgets', 'max_email_templates',
            'max_rate_plans', 'negative_balance_limit', 'monthly_service_fee_bonus_threshold',
            'is_trial', 'is_recommended', 'addons',
        ]


class TariffAddonPriceSerializer(serializers.ModelSerializer):
    addon = TariffAddonSerializer(read_only=True)

    class Meta:
        model = TariffAddonPrice
        fields = ['id', 'addon', 'price']


class TariffSerializer(serializers.ModelSerializer):
    """
    plan вложен целиком (не просто id) — фронт группирует список тарифов по
    plan.id и показывает план (название/лимиты/is_trial/доступные доп.
    услуги) один раз, а под ним — варианты по срокам (price/duration_days
    каждой строки Tariff, и цена доп. услуг ИМЕННО для этого срока —
    addon_prices). Лимиты/is_trial больше не дублируются на верхнем уровне
    ответа — раньше это были поля самого Tariff, теперь общий источник
    истины — вложенный plan.
    """
    plan = TariffPlanSerializer(read_only=True)
    addon_prices = TariffAddonPriceSerializer(many=True, read_only=True)

    class Meta:
        model = Tariff
        fields = [
            'id', 'plan', 'name', 'description', 'price', 'duration_days',
            'is_active', 'is_for_all', 'addon_prices', 'created_at', 'updated_at',
        ]


class TransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transaction
        fields = ['id', 'user', 'amount', 'transaction_type', 'description', 'created_at']
        read_only_fields = ['id', 'created_at']


class UserTariffAddonSerializer(serializers.ModelSerializer):
    addon_name = serializers.CharField(source='addon.name', read_only=True)
    # BooleanField(read_only=True), а не ReadOnlyField() — источник это @property
    # (deactivated_at is None), а не модельное поле; ReadOnlyField не даёт
    # drf-spectacular вывести тип (генерировался string вместо boolean).
    is_active = serializers.BooleanField(read_only=True)

    class Meta:
        model = UserTariffAddon
        fields = ['id', 'addon', 'addon_name', 'activated_at', 'deactivated_at', 'is_active', 'debt']
        read_only_fields = ['activated_at', 'deactivated_at', 'debt']


class UserTariffAddonCreateSerializer(serializers.Serializer):
    addon = serializers.PrimaryKeyRelatedField(queryset=TariffAddon.objects.filter(is_active=True))


class UserTariffAddonActivateWithPaymentSerializer(serializers.Serializer):
    """
    Тело POST /my-tariff-addons/activate_with_payment/ — включение доп.
    услуги оплатой сразу (без долга), см. payments.services.
    create_addon_activation_payment. Доступно независимо от credit_enabled.
    """
    addon = serializers.PrimaryKeyRelatedField(queryset=TariffAddon.objects.filter(is_active=True))
    provider_id = serializers.IntegerField(required=False, allow_null=True)


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Кастомный сериализатор для получения токенов с поддержкой django-axes
    и "запомнить меня" (remember_me управляет только сроком жизни refresh —
    access всегда короткий, см. settings.SIMPLE_JWT).
    """
    remember_me = serializers.BooleanField(required=False, default=False)

    def get_token(self, user):
        # Вызывается как self.get_token(...) из TokenObtainPairSerializer.validate()
        # (см. super().validate(attrs) в конце этого метода) — несмотря на то,
        # что в родителе объявлен как classmethod, self._remember_me уже
        # выставлен к этому моменту.
        token = super().get_token(user)
        remember_me = getattr(self, '_remember_me', False)
        token['remember_me'] = remember_me
        lifetime = (
            timedelta(days=settings.AUTH_REMEMBER_ME_REFRESH_DAYS)
            if remember_me else simplejwt_settings.REFRESH_TOKEN_LIFETIME
        )
        token.set_exp(lifetime=lifetime)
        return token

    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')
        request = self.context.get('request')

        # Логин принимает username ИЛИ email — резолвим email в username ДО
        # проверки блокировки/аутентификации, чтобы django-axes считал
        # неудачные попытки по одному и тому же идентификатору независимо от
        # того, что именно ввёл пользователь (иначе один аккаунт можно было
        # бы брутфорсить, чередуя username и email — у каждого будет свой
        # независимый счётчик попыток).
        if username and '@' in username:
            resolved_username = User.objects.filter(email__iexact=username).values_list(
                'username', flat=True
            ).first()
            if resolved_username:
                username = resolved_username
                attrs['username'] = username

        # 1. Проверяем, не заблокирован ли пользователь
        attempts = get_user_attempts(request, username)
        if attempts >= 5:
            raise ValidationError({
                'detail': _('Учётная запись заблокирована. Попробуйте позже.')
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
                    'detail': _('Неверное имя пользователя или пароль. Осталось попыток: %(remaining)s') % {
                        'remaining': remaining,
                    }
                })
            else:
                raise ValidationError({
                    'detail': _('Учётная запись заблокирована после 5 неудачных попыток. Попробуйте позже.')
                })

        # 4. Успешный вход — сбрасываем счётчик
        reset_attempts(request, username)

        self._remember_me = attrs.get('remember_me', False)
        return super().validate(attrs)


class CookieTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Вариант TokenRefreshSerializer для refresh-токена, приходящего из httpOnly
    cookie, а не из тела запроса (см. accounts/views.py::CookieTokenRefreshView,
    accounts/cookies.py). 'refresh' здесь не объявлен как required-поле формы —
    view сам подставляет значение из cookie в data перед is_valid().

    Логика ротации продублирована из родителя (а не просто super().validate()),
    потому что родительский refresh.set_exp() без аргументов сбрасывает срок
    жизни на глобальный SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'] — это стёрло бы
    remember_me-продление при каждом обновлении. Здесь вместо этого читаем
    remember_me из claim'а самого токена (он просто копируется при ротации,
    т.к. rest_framework_simplejwt мутирует один и тот же объект токена) и
    заново применяем правильный срок.
    """
    refresh = serializers.CharField(required=False)

    def validate(self, attrs):
        try:
            refresh = RefreshToken(attrs['refresh'])
        except TokenError as e:
            raise InvalidToken(e.args[0])

        remember_me = bool(refresh.get('remember_me', False))
        data = {'access': str(refresh.access_token)}

        if simplejwt_settings.ROTATE_REFRESH_TOKENS:
            if simplejwt_settings.BLACKLIST_AFTER_ROTATION:
                try:
                    refresh.blacklist()
                except AttributeError:
                    pass
            refresh.set_jti()
            refresh.set_iat()
            lifetime = (
                timedelta(days=settings.AUTH_REMEMBER_ME_REFRESH_DAYS)
                if remember_me else simplejwt_settings.REFRESH_TOKEN_LIFETIME
            )
            refresh.set_exp(lifetime=lifetime)
            data['refresh'] = str(refresh)

        data['remember_me'] = remember_me
        return data


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
        style={'input_type': 'password'}
    )
    password_confirm = serializers.CharField(
        write_only=True,
        required=True,
        style={'input_type': 'password'}
    )
    tariff_id = serializers.PrimaryKeyRelatedField(
        source='tariff',
        queryset=Tariff.objects.filter(is_active=True, is_for_all=True),
        required=False,
        allow_null=True,
        write_only=True,
        help_text='Выбранный тариф. Если не указан или указан пробный — назначается сразу. '
                   'Если указан платный тариф — аккаунт создаётся без активной подписки, '
                   'её нужно будет оплатить через /api/tariffs/{id}/subscribe/.'
    )

    class Meta:
        model = User
        fields = [
            'username', 'email', 'first_name', 'last_name',
            'password', 'password_confirm', 'phone', 'company_name', 'tariff_id', 'currency',
            # Необязательные поля профиля — те же, что и в UserProfileUpdateSerializer,
            # форма регистрации может предложить заполнить их сразу ("можно
            # изменить позже в профиле"), но ничего не требует.
            'legal_name', 'inn', 'ogrn', 'legal_address',
            'timezone', 'language', 'check_in_time', 'check_out_time',
            'child_price_age_from', 'child_price_age_to',
        ]
        extra_kwargs = {
            'username': {'required': True},
            'email': {'required': True},
            'first_name': {'required': False, 'allow_blank': True},
            'last_name': {'required': False, 'allow_blank': True},
            'phone': {'required': True, 'allow_blank': False, 'allow_null': False},
            'company_name': {'required': True, 'allow_blank': False, 'allow_null': False},
            # Единственное место, где валюту вообще можно выбрать — дальше она
            # не редактируется (см. UserSerializer.read_only_fields,
            # UserProfileUpdateSerializer), чтобы не разъезжались валюты уже
            # созданных броней/тарифов/платежей. Необязательное — по умолчанию
            # модель ставит RUB (User.currency default='RUB').
            'currency': {'required': False},
        }

    def validate(self, data):
        if data['password'] != data['password_confirm']:
            raise serializers.ValidationError({"password_confirm": _("Пароли не совпадают")})

        from core.utils import validate_child_age_settings
        validate_child_age_settings(data.get('child_price_age_from'), data.get('child_price_age_to'))

        return data

    def create(self, validated_data):
        validated_data.pop('password_confirm')
        password = validated_data.pop('password')
        chosen_tariff = validated_data.pop('tariff', None)
        user = User(**validated_data)
        user.set_password(password)

        if chosen_tariff and not chosen_tariff.is_trial:
            # Платный тариф выбран, но не оплачен — аккаунт создаётся замороженным,
            # подписка активируется после оплаты через /api/tariffs/{id}/subscribe/
            user.tariff = None
            user.subscription_expires_at = None
        else:
            trial_tariff = chosen_tariff if (chosen_tariff and chosen_tariff.is_trial) else (
                Tariff.objects.filter(is_active=True, plan__is_trial=True).first()
            )
            if trial_tariff:
                user.tariff = trial_tariff
                user.subscription_expires_at = timezone.now() + timedelta(days=trial_tariff.duration_days)

        user.is_active = False
        user.save()
        return user


class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Без проверки существования email в validate_email — намеренно (см.
    ResendConfirmationSerializer ниже, тот же принцип): 400 "пользователь не
    найден" здесь раньше позволял перебором email узнавать, кто
    зарегистрирован, что для сброса ПАРОЛЯ чувствительнее, чем для
    подтверждения email. Ответ вьюхи теперь одинаковый независимо от
    существования аккаунта — см. PasswordResetRequestView.
    """
    email = serializers.EmailField(required=True)


class ResendConfirmationSerializer(serializers.Serializer):
    """
    Без проверки существования email в validate_email — намеренно, чтобы
    ответ не позволял перебором узнавать, зарегистрирован ли такой email.
    """
    email = serializers.EmailField(required=True)


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(required=True)
    uidb64 = serializers.CharField(required=True)  # или передаём token целиком
    new_password = serializers.CharField(required=True, validators=[validate_password])
    new_password_confirm = serializers.CharField(required=True)

    def validate(self, data):
        if data['new_password'] != data['new_password_confirm']:
            raise serializers.ValidationError({"new_password_confirm": _("Пароли не совпадают")})
        return data