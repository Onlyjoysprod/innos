from rest_framework import permissions
from rest_framework.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


class IsOwner(permissions.BasePermission):
    """
    Проверяет, что объект принадлежит текущему пользователю.
    Подходит для моделей с полем/свойством 'user' (Hotel, Unit — на Unit это
    property, возвращающее hotel.user либо owner), для моделей, где владелец
    достижим через 'hotel' (UnitCategory), и для всего, что ссылается на
    бронируемую единицу через 'unit' (Booking).
    """

    def has_object_permission(self, request, view, obj):
        if request.user.is_superuser:
            return True

        # Менеджер работает с данными своего владельца, а не со своими —
        # obj.user/obj.hotel.user/obj.unit.user всегда указывает на
        # владельца, поэтому сравниваем с effective_owner, а не с самим
        # request.user напрямую.
        owner = request.user.effective_owner

        if hasattr(obj, 'user'):
            return obj.user == owner
        if hasattr(obj, 'hotel') and hasattr(obj.hotel, 'user'):
            return obj.hotel.user == owner
        if hasattr(obj, 'unit') and hasattr(obj.unit, 'user'):
            return obj.unit.user == owner

        return False


class IsOwnerOrReadOnly(permissions.BasePermission):
    """
    Чтение доступно всем, изменение только владельцу.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return IsOwner().has_object_permission(request, view, obj)


class IsAccountOwner(permissions.BasePermission):
    """
    Запись доступна только владельцу аккаунта, не менеджеру — для
    биллинга (тарифы/платежи/возвраты), создания/удаления отелей и
    управления самими сотрудниками. Чтение (GET) не ограничивает — это
    даёт использовать один и тот же класс и там, где нужно закрыть только
    write (HotelViewSet), и в чисто POST-действиях (subscribe/refund/staff),
    где эта оговорка ничего не меняет.
    """
    message = _('Это действие доступно только владельцу аккаунта.')

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        user = request.user
        return bool(user and user.is_authenticated and (user.is_superuser or user.role == 'owner'))


ACT_AS_HEADER = 'HTTP_X_ACT_AS_USER'


def get_effective_owner(request):
    """
    Единая точка определения владельца, от чьего имени выполняется запрос —
    используется и для scoping querysets на чтение (get_queryset), и для
    perform_create/nested-serializer field querysets на запись.

    Обычный пользователь (владелец или менеджер) — всегда его effective_owner,
    как и раньше. У суперпользователя нет своих отелей/тарифа/валюты — если
    бы он видел/создавал объекты "от себя", это либо привязало бы данные к
    пустому служебному аккаунту, либо (что хуже) вернуло бы вперемешку
    данные всех владельцев сразу. Поэтому суперпользователь обязан явно
    выбрать, от чьего имени действует, через заголовок
    X-Act-As-User: <id владельца>. Без заголовка возвращает None —
    вызывающий код должен трактовать это как "ничего не видно", а не
    "видно всё".
    """
    user = request.user
    if not user.is_superuser:
        return user.effective_owner

    header_val = request.META.get(ACT_AS_HEADER)
    if not header_val:
        return None

    from accounts.models import User
    try:
        return User.objects.filter(account_owner__isnull=True).get(pk=header_val)
    except (User.DoesNotExist, ValueError, TypeError):
        raise ValidationError({
            'detail': _('X-Act-As-User: владелец с таким id не найден')
        })


def resolve_owner_for_write(request):
    """
    Как get_effective_owner(), но для записи (perform_create) — там None
    недопустим (нельзя создать объект "ничей"), поэтому сразу поднимает
    понятную ошибку вместо того, чтобы вызывающему коду каждый раз проверять
    None самостоятельно.
    """
    owner = get_effective_owner(request)
    if owner is None:
        raise ValidationError({
            'detail': _('Суперпользователь должен указать заголовок X-Act-As-User '
                        'с id владельца, от имени которого выполняется действие')
        })
    return owner


def get_effective_hotels_queryset(request):
    """
    Отели, доступные "эффективному" пользователю запроса — как
    user.get_accessible_hotels(), но корректно работает и для
    суперпользователя, действующего через X-Act-As-User (у которого своего
    account_owner/effective_owner нет, поэтому сам метод модели для него
    всегда пуст). Обычным пользователям (владелец/менеджер) — без изменений,
    включая ограничение по назначенным локациям.
    """
    user = request.user
    if not user.is_superuser:
        return user.get_accessible_hotels()
    from hotels.models import Hotel
    owner = get_effective_owner(request)
    return Hotel.objects.filter(user=owner) if owner else Hotel.objects.none()


def get_effective_units_queryset(request):
    """Юниты, доступные "эффективному" пользователю запроса — см. get_effective_hotels_queryset."""
    user = request.user
    if not user.is_superuser:
        return user.get_accessible_units()
    from django.db.models import Q
    from units.models import Unit
    owner = get_effective_owner(request)
    if not owner:
        return Unit.objects.none()
    return Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner))


class HasActiveSubscription(permissions.BasePermission):
    """
    Чтение доступно всегда. Запись запрещена в двух случаях (кроме оплаты
    подписки/погашения долга, которые идут через отдельные, не защищённые
    этим классом эндпоинты — иначе заблокированный владелец не смог бы
    расплатиться):
    - подписка не активна (истёк срок действия тарифа);
    - совокупный долг (TariffDebt + ServiceFeeDebt) достиг лимита тарифа
      (accounts.models.User.is_debt_blocked) — тот же эффект, разное сообщение.
    """
    message = _('Ваша подписка неактивна. Оплатите тариф, чтобы продолжить работу.')
    debt_message = _('Отрицательный баланс превысил допустимый лимит. Погасите долг, чтобы продолжить работу.')

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        user = request.user
        if not user or not user.is_authenticated or user.is_superuser:
            return True
        # У менеджера нет своего тарифа/подписки — смотрим на владельца.
        owner = user.effective_owner
        if not owner.has_active_subscription():
            self.message = _('Ваша подписка неактивна. Оплатите тариф, чтобы продолжить работу.')
            return False
        if owner.is_debt_blocked():
            self.message = self.debt_message
            return False
        return True
