# hotels/filters.py

from django.contrib.admin import SimpleListFilter
from django.contrib.auth import get_user_model
from django.db import models
from .models import Hotel, Room

User = get_user_model()


# ============ Фильтры для Отелей ============

class HotelOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу отеля"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(user_id=self.value())
        return queryset


# ============ Фильтры для Номеров ============

class RoomOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для номеров"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(hotels__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(hotel__user_id=self.value())
        return queryset


class RoomHotelFilter(SimpleListFilter):
    """Фильтр по отелю для номеров"""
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
            return queryset.filter(hotel_id=self.value())
        return queryset


# ============ Фильтры для Цен номеров ============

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


# ============ Фильтры для Бронирований ============

class BookingOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для бронирований (универсальный: отели + апартаменты)"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        owners = User.objects.filter(
            models.Q(hotels__isnull=False) | models.Q(apartments__isnull=False)
        ).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                models.Q(room__hotel__user_id=self.value()) |
                models.Q(apartment__user_id=self.value())
            )
        return queryset


class BookingHotelFilter(SimpleListFilter):
    """Фильтр по отелю для бронирований"""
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


class BookingRoomFilter(SimpleListFilter):
    """Фильтр по номеру для бронирований"""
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


class BookingApartmentFilter(SimpleListFilter):
    """Фильтр по апартаментам для бронирований"""
    title = 'Апартаменты'
    parameter_name = 'apartment'

    def lookups(self, request, model_admin):
        from apartments.models import Apartment
        owner_id = request.GET.get('owner', None)
        apartments = Apartment.objects.all()
        if owner_id:
            apartments = apartments.filter(user_id=owner_id)
        return [(apt.id, apt.name) for apt in apartments]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(apartment_id=self.value())
        return queryset


class BookingTypeFilter(SimpleListFilter):
    """Фильтр по типу бронирования (отель или апартаменты)"""
    title = 'Тип объекта'
    parameter_name = 'booking_type'

    def lookups(self, request, model_admin):
        return [
            ('hotel', 'Отель'),
            ('apartment', 'Апартаменты'),
        ]

    def queryset(self, request, queryset):
        if self.value() == 'hotel':
            return queryset.filter(room__isnull=False)
        elif self.value() == 'apartment':
            return queryset.filter(apartment__isnull=False)
        return queryset


# ============ Фильтры для Апартаментов ============

class ApartmentOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для апартаментов"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        from apartments.models import Apartment
        owners = User.objects.filter(apartments__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(user_id=self.value())
        return queryset


# ============ Фильтры для Цен апартаментов ============

class ApartmentPriceOwnerFilter(SimpleListFilter):
    """Фильтр по владельцу для цен апартаментов"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        from apartments.models import Apartment
        owners = User.objects.filter(apartments__isnull=False).distinct()
        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(apartment__user_id=self.value())
        return queryset


class ApartmentPriceApartmentFilter(SimpleListFilter):
    """Фильтр по апартаментам для цен апартаментов"""
    title = 'Апартаменты'
    parameter_name = 'apartment'

    def lookups(self, request, model_admin):
        from apartments.models import Apartment
        owner_id = request.GET.get('owner', None)
        apartments = Apartment.objects.all()
        if owner_id:
            apartments = apartments.filter(user_id=owner_id)
        return [(apt.id, apt.name) for apt in apartments]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(apartment_id=self.value())
        return queryset