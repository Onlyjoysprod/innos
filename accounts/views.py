# accounts/views.py

from django.core.mail import send_mail
from django.conf import settings
from django.urls import reverse
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.utils.encoding import force_bytes, force_str
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rest_framework import viewsets, status, generics, permissions, serializers
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.throttling import AnonRateThrottle
from rest_framework.filters import SearchFilter
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError
from drf_spectacular.utils import extend_schema, inline_serializer
from drf_spectacular.types import OpenApiTypes
from .throttles import RegisterThrottle, ResendConfirmationThrottle, PasswordResetThrottle
from .cookies import REFRESH_COOKIE_NAME, set_refresh_cookie, clear_refresh_cookie
from core.permissions import IsAccountOwner, resolve_owner_for_write, get_effective_owner, HasActiveSubscription
from uploads.serializers import UploadSerializer
from payments.serializers import PaymentSerializer

from .models import Tariff, Transaction, EmailConfirmation, TariffAddon, UserTariffAddon
from .serializers import (
    UserSerializer, TariffSerializer, TransactionSerializer,
    RegisterSerializer, UserProfileUpdateSerializer, ChangePasswordSerializer,
    PasswordResetRequestSerializer, PasswordResetConfirmSerializer,
    CustomTokenObtainPairSerializer, CookieTokenRefreshSerializer,
    ResendConfirmationSerializer, StaffCreateSerializer, StaffSerializer,
    TariffAddonSerializer, UserTariffAddonSerializer, UserTariffAddonCreateSerializer,
    UserTariffAddonActivateWithPaymentSerializer,
)
import uuid
from django.utils import timezone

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
    # Поиск/фильтр по роли имеют смысл только для суперпользователя — он
    # строит из этого списка "owner picker" (кого выбрать в X-Act-As-User).
    # Обычным пользователям не нужны — их queryset и так ограничен собой.
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_fields = ['role']
    search_fields = ['username', 'email']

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
                'detail': _('У вас нет прав для просмотра этого пользователя')
            })
        return obj

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def me(self, request):
        """
        Получить информацию о текущем пользователе
        """
        serializer = self.get_serializer(request.user)
        return Response(serializer.data)

    @action(detail=False, methods=['post'], url_path='me/public-key', permission_classes=[IsAuthenticated, IsAccountOwner])
    def public_key(self, request):
        """
        Сгенерировать (перевыпустить) публичный ключ для виджета
        бронирования. Старый ключ перестаёт работать сразу же.
        """
        key = request.user.generate_public_key()
        return Response({'public_key': key})

    def perform_create(self, serializer):
        """
        Создание пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': _('Только администратор может создавать пользователей')
            })
        serializer.save()

    def perform_update(self, serializer):
        """
        Обновление пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': _('Только администратор может изменять пользователей')
            })
        serializer.save()

    def perform_destroy(self, instance):
        """
        Удаление пользователя (только для суперпользователя)
        """
        if not self.request.user.is_superuser:
            raise ValidationError({
                'detail': _('Только администратор может удалять пользователей')
            })
        instance.delete()

    @extend_schema(request=UserProfileUpdateSerializer, responses={200: UserProfileUpdateSerializer})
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

    @extend_schema(
        methods=['POST'],
        request={'multipart/form-data': inline_serializer('AvatarUploadRequest', {
            'file': serializers.FileField(),
        })},
        responses={201: UploadSerializer},
    )
    @extend_schema(methods=['DELETE'], request=None, responses={204: None})
    @action(detail=False, methods=['post', 'delete'], url_path='me/avatar')
    def avatar(self, request):
        """
        Загрузить/заменить (POST, multipart, поле 'file') или удалить (DELETE)
        аватар текущего пользователя. Хранится как Upload(user=...),
        максимум один на пользователя — новый файл заменяет старый.
        """
        from uploads.models import Upload

        user = request.user
        if request.method == 'DELETE':
            deleted, _unused = Upload.objects.filter(user=user).delete()
            if not deleted:
                raise ValidationError({'detail': _('Аватар не найден')})
            return Response(status=status.HTTP_204_NO_CONTENT)

        file = request.FILES.get('file')
        if not file:
            raise ValidationError({'detail': _("Необходимо передать файл в поле 'file'")})

        # У пользователя может быть только один аватар — старый удаляем
        Upload.objects.filter(user=user).delete()

        upload = Upload(user=user, file=file, media_type='image', is_main=True)
        upload.save()

        return Response(UploadSerializer(upload).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=ChangePasswordSerializer,
        responses={200: inline_serializer('ChangePasswordResponse', {'detail': serializers.CharField()})},
    )
    @action(detail=False, methods=['post'], url_path='me/change-password')
    def change_password(self, request):
        """
        Смена пароля текущего пользователя
        """
        user = request.user
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        if not user.check_password(serializer.validated_data['old_password']):
            raise ValidationError({"old_password": _("Неверный текущий пароль")})

        user.set_password(serializer.validated_data['new_password'])
        user.save()

        return Response({"detail": _("Пароль успешно изменён")})


class StaffViewSet(viewsets.ModelViewSet):
    """
    Управление менеджерами текущего владельца. Доступно только владельцу
    (не менеджеру — иначе менеджер мог бы завести себе замену/сообщника).
    Менеджер заводится владельцем напрямую (логин+пароль сразу активны) —
    это не самостоятельная регистрация, поэтому без email-подтверждения.
    """
    permission_classes = [IsAuthenticated, IsAccountOwner]
    http_method_names = ['get', 'post', 'patch', 'delete']

    def get_serializer_class(self):
        if self.action == 'create':
            return StaffCreateSerializer
        return StaffSerializer

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return User.objects.none()
        if self.request.user.is_superuser:
            owner = get_effective_owner(self.request)
            return User.objects.filter(account_owner=owner) if owner else User.objects.none()
        return User.objects.filter(account_owner=self.request.user)

    def perform_create(self, serializer):
        owner = resolve_owner_for_write(self.request)
        tariff = owner.tariff
        if tariff:
            manager_count = User.objects.filter(account_owner=owner, role='manager').count()
            if manager_count >= tariff.max_managers:
                raise ValidationError({
                    'detail': _('Вы достигли лимита менеджеров по вашему тарифу "%(name)s". '
                                'Максимум: %(max)s.') % {'name': tariff.name, 'max': tariff.max_managers}
                })
        serializer.save()

    @extend_schema(
        request=inline_serializer('SetHotelAccessRequest', {
            'hotel_ids': serializers.ListField(child=serializers.IntegerField()),
        }),
        responses={200: StaffSerializer},
    )
    @action(detail=True, methods=['post'])
    def set_hotel_access(self, request, pk=None):
        """
        Заменить полный список отелей, доступных менеджеру (только для
        restrict_to_assigned_locations=True — иначе доступ и так полный).
        Тело: {"hotel_ids": [1, 2, ...]}.
        """
        from hotels.models import Hotel, ManagerHotelAccess
        manager = self.get_object()
        hotel_ids = request.data.get('hotel_ids', [])
        if not isinstance(hotel_ids, list):
            raise ValidationError({'detail': _('hotel_ids должен быть списком')})

        owner = resolve_owner_for_write(request)
        hotels = Hotel.objects.filter(id__in=hotel_ids, user=owner)
        if len(hotels) != len(set(hotel_ids)):
            found_ids = set(hotels.values_list('id', flat=True))
            missing = [hid for hid in hotel_ids if hid not in found_ids]
            raise ValidationError({
                'detail': _('Отели с ID %(missing)s не найдены или не принадлежат вам') % {'missing': missing}
            })

        ManagerHotelAccess.objects.filter(manager=manager).delete()
        ManagerHotelAccess.objects.bulk_create([
            ManagerHotelAccess(manager=manager, hotel=hotel) for hotel in hotels
        ])
        return Response(StaffSerializer(manager).data)

    @extend_schema(
        request=inline_serializer('SetUnitAccessRequest', {
            'unit_ids': serializers.ListField(child=serializers.IntegerField()),
        }),
        responses={200: StaffSerializer},
    )
    @action(detail=True, methods=['post'])
    def set_unit_access(self, request, pk=None):
        """
        Заменить полный список единиц, доступных менеджеру напрямую (для
        самостоятельных единиц без отеля, либо точечно внутри отеля).
        Тело: {"unit_ids": [1, 2, ...]}.
        """
        from django.db.models import Q
        from units.models import Unit, ManagerUnitAccess
        manager = self.get_object()
        unit_ids = request.data.get('unit_ids', [])
        if not isinstance(unit_ids, list):
            raise ValidationError({'detail': _('unit_ids должен быть списком')})

        owner = resolve_owner_for_write(request)
        units = Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner), id__in=unit_ids)
        if len(units) != len(set(unit_ids)):
            found_ids = set(units.values_list('id', flat=True))
            missing = [uid for uid in unit_ids if uid not in found_ids]
            raise ValidationError({
                'detail': _('Единицы с ID %(missing)s не найдены или не принадлежат вам') % {'missing': missing}
            })

        ManagerUnitAccess.objects.filter(manager=manager).delete()
        ManagerUnitAccess.objects.bulk_create([
            ManagerUnitAccess(manager=manager, unit=unit) for unit in units
        ])
        return Response(StaffSerializer(manager).data)


class CustomTokenObtainPairView(TokenObtainPairView):
    """
    Логин по JWT с поддержкой блокировки через django-axes (сообщает
    количество оставшихся попыток / блокировку аккаунта) и "запомнить меня".

    Refresh-токен в ответе НЕ возвращается в теле — уходит в httpOnly cookie
    (accounts/cookies.py), недоступную для JS на странице. Тело содержит
    только access, которым фронт управляет сам (память/localStorage).
    """
    serializer_class = CustomTokenObtainPairSerializer

    @extend_schema(responses={200: inline_serializer('TokenObtainPairResponse', {
        'access': serializers.CharField(),
    })})
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if response.status_code == 200:
            refresh = response.data.pop('refresh', None)
            if refresh:
                remember_me = bool(request.data.get('remember_me', False))
                set_refresh_cookie(response, refresh, remember_me)
        return response


class CookieTokenRefreshView(TokenRefreshView):
    """
    Обновление access-токена: refresh читается из httpOnly cookie, а не из
    тела запроса (фронт вообще не видит и не передаёт refresh явно). При
    ротации выдаётся новая cookie с новым refresh — старый сразу в blacklist.
    """
    serializer_class = CookieTokenRefreshSerializer

    @extend_schema(request=OpenApiTypes.NONE, responses={200: inline_serializer('TokenRefreshResponse', {
        'access': serializers.CharField(),
    })})
    def post(self, request, *args, **kwargs):
        refresh_token = request.COOKIES.get(REFRESH_COOKIE_NAME)
        if not refresh_token:
            raise ValidationError({'detail': _('Refresh token отсутствует')})

        serializer = self.get_serializer(data={'refresh': refresh_token})
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        new_refresh = data.pop('refresh', None)
        remember_me = data.pop('remember_me', False)

        response = Response(data, status=status.HTTP_200_OK)
        if new_refresh:
            set_refresh_cookie(response, new_refresh, remember_me)
        return response


class LogoutView(APIView):
    """
    Выход из системы: отзывает (blacklist) refresh-токен из httpOnly cookie
    и стирает саму cookie. Access-токен, выданный ранее, остаётся действителен
    до истечения своего (короткого) времени жизни — это стандартное
    ограничение JWT-подхода без хранения состояния на каждый access-токен.

    Идемпотентно: отсутствие/невалидность cookie не считается ошибкой — цель
    эндпоинта "пользователь вышел", а не "докажи, что у тебя был токен".
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(request=OpenApiTypes.NONE, responses={205: inline_serializer('LogoutResponse', {
        'detail': serializers.CharField(),
    })})
    def post(self, request):
        refresh_token = request.COOKIES.get(REFRESH_COOKIE_NAME)
        if refresh_token:
            try:
                RefreshToken(refresh_token).blacklist()
            except TokenError:
                pass
        response = Response({'detail': _('Вы вышли из системы')}, status=status.HTTP_205_RESET_CONTENT)
        clear_refresh_cookie(response)
        return response


class TariffViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API для просмотра тарифов (только чтение, публично — используется в
    т.ч. на лендинге для неавторизованных посетителей) и оформления
    подписки (subscribe — уже авторизованное действие, см. его собственный
    permission_classes на @action ниже, дефолт вьюсета его не затрагивает).
    """
    queryset = Tariff.objects.filter(is_active=True, is_for_all=True)
    serializer_class = TariffSerializer
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        request=inline_serializer('SubscribeRequest', {
            'provider_id': serializers.IntegerField(
                required=False,
                help_text='Явный выбор способа оплаты — id из GET /api/v1/payment-providers/. '
                          'Не указан — сервер выбирает сам (баланс, если хватает, иначе провайдер по умолчанию).',
            ),
        }),
        responses={200: PaymentSerializer, 201: PaymentSerializer},
        description='Оформить/продлить подписку на тариф — создаёт (или возвращает уже существующий '
                     'неоплаченный) Payment(payment_type=subscription), не Tariff.',
    )
    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, IsAccountOwner])
    def subscribe(self, request, pk=None):
        """
        Оформить/продлить подписку на данный тариф.
        Доступно даже при замороженной подписке (иначе не расплатиться).

        Если у пользователя уже есть неоплаченный платёж за этот же тариф
        (например, потерял ссылку на оплату) — просто возвращает его же
        (200), новый не создаётся. Если неоплаченный платёж есть, но за
        другой тариф — отклоняет с указанием, что сначала нужно отменить
        его через POST /api/payments/{id}/cancel/.

        Также отклоняется, если:
        - тариф пробный (назначается только при регистрации);
        - текущее количество отелей/апартаментов/номеров/услуг превышает
          лимиты выбранного тарифа (сменить тариф на меньший нельзя, пока
          не приведёте количество объектов в соответствие).

        Способ оплаты — необязательное поле `provider_id`. Если не указан,
        сервер сам выбирает: спишет с баланса, если средств достаточно,
        иначе — тестовый провайдер по умолчанию. Фронт должен предлагать
        пользователю явный выбор (в том числе провайдера «Баланс», если
        баланса хватает на выбранный тариф) и передавать выбранный
        provider_id — список активных провайдеров: GET /api/v1/payment-providers/.
        """
        tariff = self.get_object()

        from payments.models import PaymentProvider
        from payments.services import create_subscription_payment, get_pending_subscription_payment

        provider = None
        provider_id = request.data.get('provider_id')
        if provider_id:
            try:
                provider = PaymentProvider.objects.get(pk=provider_id, is_active=True)
            except PaymentProvider.DoesNotExist:
                raise ValidationError({'detail': _('Провайдер не найден или неактивен')})

        already_pending = get_pending_subscription_payment(request.user)
        payment = create_subscription_payment(request.user, tariff, provider=provider)
        is_existing = already_pending is not None and already_pending.id == payment.id
        response_status = status.HTTP_200_OK if is_existing else status.HTTP_201_CREATED
        return Response(PaymentSerializer(payment).data, status=response_status)


class TariffAddonViewSet(viewsets.ReadOnlyModelViewSet):
    """Каталог доп. услуг тарифов — публичный список, как TariffViewSet (используется на лендинге)."""
    queryset = TariffAddon.objects.filter(is_active=True)
    serializer_class = TariffAddonSerializer
    permission_classes = [permissions.AllowAny]


class UserTariffAddonViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Доп. услуги владельца на уже действующем тарифе — включение/отключение
    доступно в любой момент (не только при покупке тарифа), с долгом на
    полную месячную стоимость и защитой от накрутки при переключении в
    тот же день, см. payments.services.activate_tariff_addon/
    deactivate_tariff_addon/preview_deactivate_tariff_addon.
    """
    serializer_class = UserTariffAddonSerializer
    permission_classes = [IsAuthenticated, IsAccountOwner, HasActiveSubscription]

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return UserTariffAddon.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return UserTariffAddon.objects.filter(owner=owner) if owner else UserTariffAddon.objects.none()
        return UserTariffAddon.objects.filter(owner=user.effective_owner)

    @extend_schema(
        request=UserTariffAddonCreateSerializer,
        responses={201: inline_serializer('UserTariffAddonActivateResponse', {
            'user_addon': UserTariffAddonSerializer(),
            'debt_created': inline_serializer('TariffAddonDebtCreated', {
                'reference': serializers.CharField(),
                'amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            }, required=False, allow_null=True),
        })},
        description='Включить доп. услугу на уже действующем тарифе — сразу начисляет TariffDebt '
                    'на полную месячную стоимость (debt_created — null, если сумма к начислению 0).',
    )
    def create(self, request, *args, **kwargs):
        from payments.services import activate_tariff_addon

        serializer = UserTariffAddonCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner = resolve_owner_for_write(request) if request.user.is_superuser else request.user.effective_owner
        user_addon = activate_tariff_addon(owner, serializer.validated_data['addon'])
        return Response({
            'user_addon': UserTariffAddonSerializer(user_addon).data,
            'debt_created': {'reference': user_addon.debt.reference, 'amount': user_addon.debt.amount}
            if user_addon.debt else None,
        }, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=UserTariffAddonActivateWithPaymentSerializer,
        responses={201: PaymentSerializer},
        description='Включить доп. услугу оплатой СРАЗУ (без долга) — провайдер или баланс. Доступно '
                    'независимо от credit_enabled: единственный способ, если кредит выключен, иначе — '
                    'альтернатива POST /my-tariff-addons/ (активация в долг). Услуга активируется по '
                    'факту оплаты (см. Payment.status) — синхронно для balance/тестового провайдера, '
                    'по вебхуку для реального.',
    )
    @action(detail=False, methods=['post'])
    def activate_with_payment(self, request):
        from payments.models import PaymentProvider
        from payments.services import create_addon_activation_payment

        serializer = UserTariffAddonActivateWithPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner = resolve_owner_for_write(request) if request.user.is_superuser else request.user.effective_owner

        provider = None
        provider_id = serializer.validated_data.get('provider_id')
        if provider_id:
            provider = PaymentProvider.objects.filter(pk=provider_id, is_active=True).first()
            if not provider:
                raise ValidationError({'detail': _('Провайдер не найден или неактивен')})

        payment = create_addon_activation_payment(owner, serializer.validated_data['addon'], provider=provider)
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        responses={200: inline_serializer('TariffAddonDeactivatePreview', {
            'outcome': serializers.ChoiceField(choices=['voided', 'retained'], allow_null=True),
            'amount': serializers.DecimalField(max_digits=10, decimal_places=2, allow_null=True),
        })},
        description='Расчёт ДО реального отключения — voided (отключаете в день включения, долг ещё '
                    'не погашен — будет аннулирован), retained (долг останется), null (долга не было).',
    )
    @action(detail=True, methods=['get'])
    def deactivate_preview(self, request, pk=None):
        from payments.services import preview_deactivate_tariff_addon

        user_addon = self.get_object()
        outcome, amount = preview_deactivate_tariff_addon(user_addon)
        return Response({'outcome': outcome, 'amount': amount})

    @extend_schema(
        request=None,
        responses={200: inline_serializer('UserTariffAddonDeactivateResponse', {
            'user_addon': UserTariffAddonSerializer(),
            'debt_voided': inline_serializer('TariffAddonDebtVoided', {
                'amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            }, required=False),
            'debt_retained': inline_serializer('TariffAddonDebtRetained', {
                'amount': serializers.DecimalField(max_digits=10, decimal_places=2),
            }, required=False),
        })},
        description='Отключить доп. услугу — тело не нужно (объект берётся из URL). debt_voided/'
                    'debt_retained — присутствует не более одного из двух, см. deactivate_preview.',
    )
    @action(detail=True, methods=['post'])
    def deactivate(self, request, pk=None):
        from payments.services import deactivate_tariff_addon

        user_addon = self.get_object()
        outcome, amount = deactivate_tariff_addon(user_addon)
        key = {'voided': 'debt_voided', 'retained': 'debt_retained'}.get(outcome)
        result = {key: {'amount': amount}} if key else {}
        return Response({'user_addon': UserTariffAddonSerializer(user_addon).data, **result})


class TransactionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API для просмотра транзакций
    """
    serializer_class = TransactionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """
        Возвращает транзакции в зависимости от прав:
        - Суперпользователь → транзакции владельца, указанного в X-Act-As-User
          (без заголовка — ничего)
        - Обычный пользователь → только свои
        """
        if getattr(self, 'swagger_fake_view', False):
            return Transaction.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Transaction.objects.filter(user=owner) if owner else Transaction.objects.none()
        return Transaction.objects.filter(user=user.effective_owner)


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

        # Ссылка для фронта (уходит в письмо пользователю)
        confirm_url = f"{settings.FRONTEND_URL}/confirm-email/{confirmation.token}/"
        # Прямая ссылка на API (только для консоли/разработки)
        api_url = f"{settings.BASE_URL}{reverse('confirm-email', kwargs={'token': confirmation.token})}"

        # Отправляем письмо
        send_mail(
            subject='Подтверждение регистрации',
            message=f'Перейдите по ссылке для подтверждения email: {confirm_url}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=True,
            html_message=f'<p>Перейдите по ссылке для подтверждения email:</p><p><a href="{confirm_url}">{confirm_url}</a></p>'
        )

        # Только для локальной разработки без настоящего SMTP — см. комментарий
        # у PasswordResetRequestView.post выше.
        if settings.DEBUG:
            print(f"Ссылка для фронта: {confirm_url}")
            print(f"Прямая ссылка на API (для разработки): {api_url}")

        return Response({
            'id': user.id,
            'username': user.username,
            'email': user.email,
            'message': _('Регистрация успешна. На вашу почту отправлена ссылка для подтверждения.')
        }, status=status.HTTP_201_CREATED)


class ConfirmEmailView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT})
    def get(self, request, token):
        """
        Идемпотентно: повторный переход по уже использованной ссылке (двойной
        клик, обновление страницы, ретрай сети после потерянного ответа) —
        200, не 404. 404 — только для токена, которого не существует вовсе
        (в т.ч. уже НЕактуального: ResendConfirmationView при перевыпуске
        меняет token и обнуляет confirmed, так что старый подтверждённый
        токен сюда не попадёт — get(token=token) ищет по актуальному значению).
        """
        try:
            confirmation = EmailConfirmation.objects.get(token=token)
        except EmailConfirmation.DoesNotExist:
            return Response({'detail': _('Ссылка недействительна')}, status=404)

        if confirmation.confirmed:
            return Response({'detail': _('Email уже подтверждён')}, status=200)

        if confirmation.is_expired():
            return Response({'detail': _('Срок действия ссылки истёк')}, status=400)

        confirmation.confirmed = True
        confirmation.save()
        user = confirmation.user
        user.is_active = True
        user.save()

        return Response({'detail': _('Email успешно подтверждён')}, status=200)


class ResendConfirmationView(APIView):
    """
    Перевыпуск ссылки подтверждения email — на случай, если пользователь
    не успел подтвердить за 24 часа (EmailConfirmation.is_expired()) и
    больше не может залогиниться, чтобы запросить это иначе (is_active=False).

    Защита от спама двухуровневая:
    - IP-throttle (3/час, как и регистрация);
    - cooldown между перевыпусками для одного и того же аккаунта
      (RESEND_COOLDOWN_SECONDS), независимо от IP.

    Ответ намеренно одинаковый независимо от того, существует ли email
    и подтверждён ли он — чтобы нельзя было перебором узнать, кто
    зарегистрирован.
    """
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ResendConfirmationThrottle]

    RESEND_COOLDOWN_SECONDS = 60
    GENERIC_RESPONSE = {
        'detail': _('Если аккаунт с таким email существует и ещё не подтверждён, '
                    'письмо с ссылкой отправлено повторно.')
    }

    @extend_schema(request=ResendConfirmationSerializer, responses={
        200: inline_serializer('ResendConfirmationResponse', {
            'detail': serializers.CharField(),
        }),
        400: inline_serializer('ResendConfirmationCooldownResponse', {
            'detail': serializers.CharField(),
            'retry_after': serializers.IntegerField(),
        }),
        429: inline_serializer('ResendConfirmationThrottledResponse', {
            'detail': serializers.CharField(),
            'retry_after': serializers.IntegerField(),
        }),
    })
    def post(self, request):
        serializer = ResendConfirmationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']

        user = User.objects.filter(email=email).first()
        if not user or user.is_active:
            return Response(self.GENERIC_RESPONSE, status=status.HTTP_200_OK)

        confirmation, created = EmailConfirmation.objects.get_or_create(user=user)
        if not created:
            seconds_since = (timezone.now() - confirmation.created_at).total_seconds()
            if seconds_since < self.RESEND_COOLDOWN_SECONDS:
                wait = int(self.RESEND_COOLDOWN_SECONDS - seconds_since)
                # Response напрямую, а не raise ValidationError({...}) — DRF
                # прогоняет detail исключения через ErrorDetail (str-подкласс)
                # рекурсивно по всем значениям словаря, retry_after пришёл бы
                # на фронт JSON-строкой "44", а не числом 44.
                return Response({
                    'detail': _('Подождите %(wait)s сек. перед повторной отправкой ссылки') % {'wait': wait},
                    'retry_after': wait,
                }, status=status.HTTP_400_BAD_REQUEST)
            confirmation.token = uuid.uuid4()
            confirmation.created_at = timezone.now()
            confirmation.confirmed = False
            confirmation.save()

        confirm_url = f"{settings.FRONTEND_URL}/confirm-email/{confirmation.token}/"
        api_url = f"{settings.BASE_URL}{reverse('confirm-email', kwargs={'token': confirmation.token})}"

        send_mail(
            subject='Подтверждение регистрации',
            message=f'Перейдите по ссылке для подтверждения email: {confirm_url}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=True,
            html_message=f'<p>Перейдите по ссылке для подтверждения email:</p><p><a href="{confirm_url}">{confirm_url}</a></p>'
        )

        if settings.DEBUG:
            print(f"Ссылка для фронта (перевыпуск): {confirm_url}")
            print(f"Прямая ссылка на API (для разработки): {api_url}")

        return Response(self.GENERIC_RESPONSE, status=status.HTTP_200_OK)


class PasswordResetRequestView(APIView):
    """
    Запрос на сброс пароля: отправляет email со ссылкой.

    Ответ намеренно одинаковый независимо от того, существует ли email —
    как и у ResendConfirmationView (см. GENERIC_RESPONSE там), чтобы нельзя
    было перебором email узнавать, кто зарегистрирован. Раньше
    validate_email серилизатора явно поднимал 400 "пользователь не
    найден" — реальная дыра для перебора (см. security-аудит 2026-08-11).
    """
    permission_classes = [permissions.AllowAny]
    throttle_classes = [PasswordResetThrottle]

    GENERIC_RESPONSE = {'detail': _('Если аккаунт с таким email существует, на него отправлена ссылка для сброса пароля.')}

    @extend_schema(request=PasswordResetRequestSerializer, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        user = User.objects.filter(email=email).first()
        if not user:
            return Response(self.GENERIC_RESPONSE, status=status.HTTP_200_OK)

        # Генерируем токен и uid
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)

        # Ссылка для фронта (уходит в письмо пользователю)
        reset_url = f"{settings.FRONTEND_URL}/reset-password/{uid}/{token}/"
        # Прямая ссылка на API (только для консоли/разработки)
        api_url = f"{settings.BASE_URL}{reverse('password-reset-confirm', kwargs={'uidb64': uid, 'token': token})}"

        send_mail(
            subject='Сброс пароля',
            message=f'Перейдите по ссылке для сброса пароля: {reset_url}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=True,
            html_message=f'<p>Перейдите по ссылке для сброса пароля:</p><p><a href="{reset_url}">{reset_url}</a></p>'
        )

        # Только для локальной разработки без настоящего SMTP (см. EMAIL_BACKEND
        # в settings.py) — на проде с реальной почтой эти строки не нужны и
        # раньше утекали бы токен сброса пароля в логи сервера, независимо
        # от EMAIL_BACKEND (см. security-аудит 2026-08-11).
        if settings.DEBUG:
            print(f"Ссылка для фронта: {reset_url}")
            print(f"Прямая ссылка на API (для разработки): {api_url}")

        return Response(self.GENERIC_RESPONSE, status=status.HTTP_200_OK)


class PasswordResetConfirmCheckView(APIView):
    """
    GET-проверка токена по ссылке из письма — отдельный класс от
    PasswordResetConfirmView (POST), хотя раньше оба метода жили в одном
    классе на двух разных путях: это давало коллизию operationId в
    OpenAPI-схеме (один и тот же класс на двух путях с разным набором
    методов) и мешало сгенерировать чистый typed-клиент на фронте.
    """
    permission_classes = [permissions.AllowAny]

    @extend_schema(responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT})
    def get(self, request, uidb64, token):
        """Проверка токена (GET-запрос по ссылке из письма)."""
        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return Response(
                {'valid': False, 'detail': _('Неверная ссылка сброса')},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not default_token_generator.check_token(user, token):
            return Response(
                {'valid': False, 'detail': _('Ссылка недействительна или истекла')},
                status=status.HTTP_400_BAD_REQUEST
            )

        return Response(
            {'valid': True, 'detail': _('Токен действителен. Отправьте POST с новым паролем.')},
            status=status.HTTP_200_OK
        )


class PasswordResetConfirmView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(request=PasswordResetConfirmSerializer, responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT})
    def post(self, request):
        """
        Установка нового пароля.
        Ожидает в теле: uidb64, token, new_password, new_password_confirm.
        """
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        uidb64 = serializer.validated_data['uidb64']
        token = serializer.validated_data['token']
        new_password = serializer.validated_data['new_password']

        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return Response(
                {'detail': _('Неверная ссылка сброса')},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not default_token_generator.check_token(user, token):
            return Response(
                {'detail': _('Ссылка недействительна или истекла')},
                status=status.HTTP_400_BAD_REQUEST
            )

        user.set_password(new_password)
        user.save()

        return Response(
            {'detail': _('Пароль успешно изменён')},
            status=status.HTTP_200_OK
        )
