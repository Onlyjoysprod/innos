# dashboard/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from datetime import datetime, timedelta
from django.db.models import Prefetch

from hotels.models import Hotel, Room
from apartments.models import Apartment
from bookings.models import Booking
from .serializers import DashboardCalendarSerializer


class DashboardViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = DashboardCalendarSerializer

    @action(detail=False, methods=['get'], url_path='calendar')
    def calendar(self, request):
        """
        Получить календарь доступности для всех объектов пользователя.
        Параметры:
            start_date (обязательно) - YYYY-MM-DD
            end_date   (обязательно) - YYYY-MM-DD
            hotel_id   (опционально) - фильтр по отелю (только для номеров)
            type       (опционально) - 'hotel' или 'apartment'
        """
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        hotel_id = request.query_params.get('hotel_id')
        obj_type = request.query_params.get('type')  # 'hotel' или 'apartment'

        if not start_date_str or not end_date_str:
            raise ValidationError({'detail': 'Необходимо указать start_date и end_date'})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': 'Неверный формат даты, используйте YYYY-MM-DD'})

        if end_date < start_date:
            raise ValidationError({'detail': 'end_date должен быть >= start_date'})

        user = request.user
        result = {}

        # ---------- Отели и номера ----------
        if obj_type is None or obj_type == 'hotel':
            hotels_qs = Hotel.objects.filter(user=user)
            if hotel_id:
                hotels_qs = hotels_qs.filter(id=hotel_id)

            # Предварительно загружаем номера (только активные)
            hotels_qs = hotels_qs.prefetch_related(
                Prefetch('rooms', queryset=Room.objects.filter(is_available=True))
            )

            # Получаем все ID номеров для этих отелей
            room_ids = Room.objects.filter(hotel__in=hotels_qs, is_available=True).values_list('id', flat=True)

            # Получаем все бронирования для этих номеров за период
            bookings_room = Booking.objects.filter(
                room_id__in=room_ids,
                status__in=['pending', 'confirmed', 'completed'],
                check_in__lt=end_date,
                check_out__gt=start_date
            )

            # Группируем бронирования по room_id
            bookings_by_room = {}
            for b in bookings_room:
                bookings_by_room.setdefault(b.room_id, []).append(b)

            # Формируем данные по отелям и номерам
            hotel_data = []
            for hotel in hotels_qs:
                rooms_data = []
                for room in hotel.rooms.all():
                    availability = self._compute_availability(
                        bookings_by_room.get(room.id, []),
                        start_date,
                        end_date
                    )
                    rooms_data.append({
                        'id': room.id,
                        'name': room.name,
                        'availability': availability
                    })
                hotel_data.append({
                    'id': hotel.id,
                    'name': hotel.name,
                    'rooms': rooms_data
                })
            result['hotels'] = hotel_data

        # ---------- Апартаменты ----------
        if obj_type is None or obj_type == 'apartment':
            apartments_qs = Apartment.objects.filter(user=user)
            # Если передан hotel_id, для апартаментов он игнорируется (или можно вернуть пустой список)

            apartment_ids = apartments_qs.values_list('id', flat=True)

            bookings_apart = Booking.objects.filter(
                apartment_id__in=apartment_ids,
                status__in=['pending', 'confirmed', 'completed'],
                check_in__lt=end_date,
                check_out__gt=start_date
            )

            bookings_by_apartment = {}
            for b in bookings_apart:
                bookings_by_apartment.setdefault(b.apartment_id, []).append(b)

            apartment_data = []
            for apt in apartments_qs:
                availability = self._compute_availability(
                    bookings_by_apartment.get(apt.id, []),
                    start_date,
                    end_date
                )
                apartment_data.append({
                    'id': apt.id,
                    'name': apt.name,
                    'availability': availability
                })
            result['apartments'] = apartment_data

        # Сериализуем ответ (опционально, но красиво)
        serializer = DashboardCalendarSerializer(data=result)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data)

    def _compute_availability(self, bookings, start_date, end_date):
        """
        Вычислить доступность для одного объекта на основе списка его бронирований.
        Возвращает словарь { 'YYYY-MM-DD': True/False }
        """
        occupied_dates = set()
        for booking in bookings:
            day = booking.check_in
            while day < booking.check_out:
                if start_date <= day < end_date:
                    occupied_dates.add(day)
                day += timedelta(days=1)

        availability = {}
        current = start_date
        while current < end_date:
            availability[current.isoformat()] = current not in occupied_dates
            current += timedelta(days=1)
        return availability