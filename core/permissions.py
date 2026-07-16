from django.shortcuts import get_object_or_404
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


def resolve_owner_for_write(request):
    """
    Определяет владельца, от имени которого создаётся/привязывается объект
    в perform_create вьюсетов (Hotel, Unit, RatePlan, Widget, Service и т.д.).

    Обычный пользователь (владелец или менеджер) — всегда его effective_owner,
    как и раньше. У суперпользователя нет своего тарифа/отелей/валюты — если
    бы он создавал объекты "от себя" (его собственный effective_owner — он
    сам), объект привязался бы к пустому служебному аккаунту, и все данные,
    которые тянутся от владельца (валюта, часовой пояс, лимиты тарифа),
    резолвились бы неверно либо создание тут же падало бы с "нет активного
    тарифа". Поэтому суперпользователь обязан явно передать owner_id
    (query-параметр или поле тела запроса) — id владельца, от имени
    которого выполняется действие.
    """
    user = request.user
    if not user.is_superuser:
        return user.effective_owner

    owner_id = request.query_params.get('owner_id') or request.data.get('owner_id')
    if not owner_id:
        raise ValidationError({
            'detail': _('Суперпользователь должен явно указать owner_id владельца, '
                        'от имени которого выполняется действие')
        })
    from accounts.models import User
    return get_object_or_404(User.objects.filter(account_owner__isnull=True), pk=owner_id)


class HasActiveSubscription(permissions.BasePermission):
    """
    Чтение доступно всегда. Запись запрещена, если подписка пользователя
    не активна (истёк срок действия тарифа) — кроме оплаты подписки,
    которая идёт через отдельный, не защищённый этим классом эндпоинт.
    """
    message = _('Ваша подписка неактивна. Оплатите тариф, чтобы продолжить работу.')

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        user = request.user
        if not user or not user.is_authenticated or user.is_superuser:
            return True
        # У менеджера нет своего тарифа/подписки — смотрим на владельца.
        return user.effective_owner.has_active_subscription()
