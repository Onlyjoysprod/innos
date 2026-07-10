from rest_framework import permissions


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

        if hasattr(obj, 'user'):
            return obj.user == request.user
        if hasattr(obj, 'hotel') and hasattr(obj.hotel, 'user'):
            return obj.hotel.user == request.user
        if hasattr(obj, 'unit') and hasattr(obj.unit, 'user'):
            return obj.unit.user == request.user

        return False


class IsOwnerOrReadOnly(permissions.BasePermission):
    """
    Чтение доступно всем, изменение только владельцу.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return IsOwner().has_object_permission(request, view, obj)


class HasActiveSubscription(permissions.BasePermission):
    """
    Чтение доступно всегда. Запись запрещена, если подписка пользователя
    не активна (истёк срок действия тарифа) — кроме оплаты подписки,
    которая идёт через отдельный, не защищённый этим классом эндпоинт.
    """
    message = 'Ваша подписка неактивна. Оплатите тариф, чтобы продолжить работу.'

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        user = request.user
        if not user or not user.is_authenticated or user.is_superuser:
            return True
        return user.has_active_subscription()
