from django.contrib.admin import SimpleListFilter
from django.contrib.auth import get_user_model
from .models import Hotel, Room

User = get_user_model()


class OwnerFilter(SimpleListFilter):
    """Фильтр по владельцу отеля"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel__user_id=self.value())
        return queryset


class HotelFilterByOwner(SimpleListFilter):
    """Фильтр по отелю, ограниченный выбранным владельцем"""
    title = 'Отель'
    parameter_name = 'hotel'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)

        hotels = Hotel.objects.all()
        if owner_id:
            hotels = hotels.filter(user_id=owner_id)

        return [(hotel.id, hotel.name) for hotel in hotels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel_id=self.value())
        return queryset


class RoomFilterByHotel(SimpleListFilter):
    """Фильтр по номеру, ограниченный выбранным отелем"""
    title = 'Номер'
    parameter_name = 'room'

    def lookups(self, request, model_admin):
        hotel_id = request.GET.get('hotel', None)
        owner_id = request.GET.get('owner', None)

        rooms = Room.objects.all()
        if hotel_id:
            rooms = rooms.filter(hotel_id=hotel_id)
        elif owner_id:
            rooms = rooms.filter(hotel__user_id=owner_id)

        return [(room.id, room.name) for room in rooms]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room_id=self.value())
        return queryset


# ============ Фильтры для Гостей ============

class GuestOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу отеля для гостей"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                booking_guests__booking__room__hotel__user_id=self.value()
            ).distinct()
        return queryset


class GuestHotelFilter(SimpleListFilter):
    """Фильтр по отелю для гостей, ограниченный выбранным владельцем"""
    title = 'Отель'
    parameter_name = 'hotel'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)

        hotels = Hotel.objects.all()
        if owner_id:
            hotels = hotels.filter(user_id=owner_id)

        return [(hotel.id, hotel.name) for hotel in hotels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                booking_guests__booking__room__hotel_id=self.value()
            ).distinct()
        return queryset


class GuestRoomFilter(SimpleListFilter):
    """Фильтр по номеру для гостей, ограниченный выбранным отелем"""
    title = 'Номер'
    parameter_name = 'room'

    def lookups(self, request, model_admin):
        hotel_id = request.GET.get('hotel', None)
        owner_id = request.GET.get('owner', None)

        rooms = Room.objects.all()
        if hotel_id:
            rooms = rooms.filter(hotel_id=hotel_id)
        elif owner_id:
            rooms = rooms.filter(hotel__user_id=owner_id)

        return [(room.id, f"{room.hotel.name} - {room.name}") for room in rooms]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                booking_guests__booking__room_id=self.value()
            ).distinct()
        return queryset


# ============ Фильтры для Услуг номеров (RoomService) ============

class RoomServiceOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для услуг номеров"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel__user_id=self.value())
        return queryset


class RoomServiceHotelFilter(SimpleListFilter):
    """Фильтр по отелю для услуг номеров"""
    title = 'Отель'
    parameter_name = 'hotel'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)

        hotels = Hotel.objects.all()
        if owner_id:
            hotels = hotels.filter(user_id=owner_id)

        return [(hotel.id, hotel.name) for hotel in hotels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel_id=self.value())
        return queryset


class RoomServiceRoomFilter(SimpleListFilter):
    """Фильтр по номеру для услуг номеров"""
    title = 'Номер'
    parameter_name = 'room'

    def lookups(self, request, model_admin):
        hotel_id = request.GET.get('hotel', None)
        owner_id = request.GET.get('owner', None)

        rooms = Room.objects.all()
        if hotel_id:
            rooms = rooms.filter(hotel_id=hotel_id)
        elif owner_id:
            rooms = rooms.filter(hotel__user_id=owner_id)

        return [(room.id, f"{room.hotel.name} - {room.name}") for room in rooms]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room_id=self.value())
        return queryset


# ============ Фильтры для Цен номеров (RoomPrice) ============

class RoomPriceOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для цен номеров"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel__user_id=self.value())
        return queryset


class RoomPriceHotelFilter(SimpleListFilter):
    """Фильтр по отелю для цен номеров"""
    title = 'Отель'
    parameter_name = 'hotel'

    def lookups(self, request, model_admin):
        owner_id = request.GET.get('owner', None)

        hotels = Hotel.objects.all()
        if owner_id:
            hotels = hotels.filter(user_id=owner_id)

        return [(hotel.id, hotel.name) for hotel in hotels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room__hotel_id=self.value())
        return queryset


class RoomPriceRoomFilter(SimpleListFilter):
    """Фильтр по номеру для цен номеров"""
    title = 'Номер'
    parameter_name = 'room'

    def lookups(self, request, model_admin):
        hotel_id = request.GET.get('hotel', None)
        owner_id = request.GET.get('owner', None)

        rooms = Room.objects.all()
        if hotel_id:
            rooms = rooms.filter(hotel_id=hotel_id)
        elif owner_id:
            rooms = rooms.filter(hotel__user_id=owner_id)

        return [(room.id, f"{room.hotel.name} - {room.name}") for room in rooms]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(room_id=self.value())
        return queryset