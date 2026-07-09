# dashboard/views.py

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from datetime import datetime, timedelta
from django.db.models import Prefetch, Q, Sum, Count
from django.utils import timezone
from drf_spectacular.utils import extend_schema

from hotels.models import Hotel, Room
from apartments.models import Apartment
from services.models import Service
from bookings.models import Booking
from bookings.serializers import BookingSerializer
from payments.models import Payment
from .serializers import DashboardCalendarSerializer, DashboardStatsSerializer, UpcomingBookingsSerializer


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

    @extend_schema(responses=DashboardStatsSerializer)
    @action(detail=False, methods=['get'], url_path='stats')
    def stats(self, request):
        """
        Общая сводка для владельца: статус подписки, счётчики объектов,
        брони по статусам, выручка от гостей (без учёта оплаты подписки).
        """
        user = request.user

        counts = {
            'hotels': Hotel.objects.filter(user=user).count(),
            'apartments': Apartment.objects.filter(user=user).count(),
            'rooms': Room.objects.filter(hotel__user=user).count(),
            'services': Service.objects.filter(user=user).count(),
        }

        bookings_qs = Booking.objects.filter(Q(room__hotel__user=user) | Q(apartment__user=user))
        counts_by_status = {
            row['status']: row['count']
            for row in bookings_qs.values('status').annotate(count=Count('id'))
        }
        booking_counts = {
            'total': bookings_qs.count(),
            'pending': counts_by_status.get('pending', 0),
            'confirmed': counts_by_status.get('confirmed', 0),
            'canceled': counts_by_status.get('canceled', 0),
            'completed': counts_by_status.get('completed', 0),
        }

        now = timezone.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        # Выручка = оплаты броней гостями (deposit/full). Оплата подписки
        # платформе — это расход владельца, а не выручка, поэтому не входит.
        guest_payments = Payment.objects.filter(user=user, payment_type__in=['deposit', 'full'])
        revenue = {
            'total_paid': guest_payments.filter(status='paid').aggregate(s=Sum('amount'))['s'] or 0,
            'this_month_paid': guest_payments.filter(
                status='paid', paid_at__gte=month_start
            ).aggregate(s=Sum('amount'))['s'] or 0,
            'pending_amount': guest_payments.filter(status='pending').aggregate(s=Sum('amount'))['s'] or 0,
        }

        expires_at = user.subscription_expires_at
        days_remaining = max((expires_at - now).days, 0) if expires_at else None

        data = {
            'subscription': {
                'tariff': user.tariff.name if user.tariff else None,
                'is_active': user.has_active_subscription(),
                'expires_at': expires_at,
                'days_remaining': days_remaining,
                'auto_renew': user.auto_renew,
            },
            'balance': user.balance,
            'counts': counts,
            'bookings': booking_counts,
            'revenue': revenue,
        }
        return Response(DashboardStatsSerializer(data).data)

    @extend_schema(responses=UpcomingBookingsSerializer)
    @action(detail=False, methods=['get'], url_path='upcoming')
    def upcoming(self, request):
        """
        Ближайшие заезды и выезды за N дней (по умолчанию 7).
        Параметр: days (опционально).
        """
        try:
            days = int(request.query_params.get('days', 7))
        except ValueError:
            raise ValidationError({'detail': 'days должен быть целым числом'})
        if days <= 0:
            raise ValidationError({'detail': 'days должен быть положительным числом'})

        user = request.user
        today = timezone.now().date()
        horizon = today + timedelta(days=days)

        bookings_qs = Booking.objects.filter(
            Q(room__hotel__user=user) | Q(apartment__user=user),
            status__in=['pending', 'confirmed'],
        )
        check_ins = bookings_qs.filter(check_in__gte=today, check_in__lte=horizon).order_by('check_in')
        check_outs = bookings_qs.filter(check_out__gte=today, check_out__lte=horizon).order_by('check_out')

        return Response({
            'check_ins': BookingSerializer(check_ins, many=True, context={'request': request}).data,
            'check_outs': BookingSerializer(check_outs, many=True, context={'request': request}).data,
        })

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