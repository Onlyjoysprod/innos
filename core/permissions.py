from rest_framework import permissions


class IsOwner(permissions.BasePermission):
    """
    Проверяет, что объект принадлежит текущему пользователю.
    Подходит для моделей, у которых есть поле 'user'.
    """

    def has_object_permission(self, request, view, obj):
        # Суперпользователь видит всё
        if request.user.is_superuser:
            return True

        # Проверяем наличие поля user
        if hasattr(obj, 'user'):
            return obj.user == request.user

        # Для Room — владелец через hotel
        if hasattr(obj, 'hotel') and hasattr(obj.hotel, 'user'):
            return obj.hotel.user == request.user

        # Для RoomService — владелец через room
        if hasattr(obj, 'room') and hasattr(obj.room, 'hotel') and hasattr(obj.room.hotel, 'user'):
            return obj.room.hotel.user == request.user

        # Для RoomPrice — владелец через room
        if hasattr(obj, 'room') and hasattr(obj.room, 'hotel') and hasattr(obj.room.hotel, 'user'):
            return obj.room.hotel.user == request.user

        # Для Apartment
        if hasattr(obj, 'apartment') and hasattr(obj.apartment, 'user'):
            return obj.apartment.user == request.user

        # Для Service — владелец через user или apartment
        if hasattr(obj, 'user'):
            return obj.user == request.user

        return False


class IsOwnerOrReadOnly(permissions.BasePermission):
    """
    Чтение доступно всем, изменение только владельцу.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return IsOwner().has_object_permission(request, view, obj)


class IsHotelOwner(permissions.BasePermission):
    """
    Проверяет, что отель принадлежит текущему пользователю.
    Используется для создания номеров.
    """

    def has_permission(self, request, view):
        if request.user.is_superuser:
            return True

        # Для POST запросов проверяем hotel в данных
        if request.method == 'POST':
            hotel_id = request.data.get('hotel')
            if hotel_id:
                from hotels.models import Hotel
                try:
                    hotel = Hotel.objects.get(id=hotel_id)
                    return hotel.user == request.user
                except Hotel.DoesNotExist:
                    return False
        return True


class IsApartmentOwner(permissions.BasePermission):
    """
    Проверяет, что апартаменты принадлежат текущему пользователю.
    Используется для создания услуг для апартаментов.
    """

    def has_permission(self, request, view):
        if request.user.is_superuser:
            return True

        if request.method == 'POST':
            apartment_id = request.data.get('apartment')
            if apartment_id:
                from apartments.models import Apartment
                try:
                    apartment = Apartment.objects.get(id=apartment_id)
                    return apartment.user == request.user
                except Apartment.DoesNotExist:
                    return False
        return True