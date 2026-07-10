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

from hotels.models import Hotel
from units.models import Unit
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
            hotel_id   (опционально) - фильтр по отелю (только для единиц отелей)
            type       (опционально) - 'hotel' или 'standalone'
        """
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        hotel_id = request.query_params.get('hotel_id')
        obj_type = request.query_params.get('type')  # 'hotel' или 'standalone'

        if not start_date_str or not end_date_str:
            raise ValidationError({'detail': 'Необходимо указать start_date и end_date'})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': 'Неверный формат даты, используйте YYYY-MM-DD'})

        if end_date < start_date:
            raise ValidationError({'detail': 'end_date должен быть >= start_date'})

        user = request.user.effective_owner
        result = {}

        # ---------- Отели и их единицы ----------
        if obj_type is None or obj_type == 'hotel':
            hotels_qs = Hotel.objects.filter(user=user)
            if hotel_id:
                hotels_qs = hotels_qs.filter(id=hotel_id)

            # Предварительно загружаем единицы (только активные)
            hotels_qs = hotels_qs.prefetch_related(
                Prefetch('units', queryset=Unit.objects.filter(is_active=True))
            )

            unit_ids = Unit.objects.filter(hotel__in=hotels_qs, is_active=True).values_list('id', flat=True)

            bookings_unit = Booking.objects.filter(
                unit_id__in=unit_ids,
                status__in=['pending', 'confirmed', 'completed'],
                check_in__lt=end_date,
                check_out__gt=start_date
            )

            bookings_by_unit = {}
            for b in bookings_unit:
                bookings_by_unit.setdefault(b.unit_id, []).append(b)

            hotel_data = []
            for hotel in hotels_qs:
                units_data = []
                for unit in hotel.units.all():
                    availability = self._compute_availability(
                        bookings_by_unit.get(unit.id, []),
                        start_date,
                        end_date
                    )
                    units_data.append({
                        'id': unit.id,
                        'name': unit.name,
                        'availability': availability
                    })
                hotel_data.append({
                    'id': hotel.id,
                    'name': hotel.name,
                    'units': units_data
                })
            result['hotels'] = hotel_data

        # ---------- Самостоятельные единицы (без отеля) ----------
        if obj_type is None or obj_type == 'standalone':
            standalone_qs = Unit.objects.filter(owner=user, hotel__isnull=True)

            standalone_ids = standalone_qs.values_list('id', flat=True)

            bookings_standalone = Booking.objects.filter(
                unit_id__in=standalone_ids,
                status__in=['pending', 'confirmed', 'completed'],
                check_in__lt=end_date,
                check_out__gt=start_date
            )

            bookings_by_standalone = {}
            for b in bookings_standalone:
                bookings_by_standalone.setdefault(b.unit_id, []).append(b)

            standalone_data = []
            for unit in standalone_qs:
                availability = self._compute_availability(
                    bookings_by_standalone.get(unit.id, []),
                    start_date,
                    end_date
                )
                standalone_data.append({
                    'id': unit.id,
                    'name': unit.name,
                    'availability': availability
                })
            result['standalone_units'] = standalone_data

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
        user = request.user.effective_owner

        counts = {
            'hotels': Hotel.objects.filter(user=user).count(),
            'units': Unit.objects.filter(Q(hotel__user=user) | Q(owner=user)).count(),
            'services': Service.objects.filter(user=user).count(),
        }

        bookings_qs = Booking.objects.filter(Q(unit__hotel__user=user) | Q(unit__owner=user))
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
        manual_bookings = bookings_qs.filter(is_manual=True)

        total_paid = guest_payments.filter(status='paid').aggregate(s=Sum('amount'))['s'] or 0
        this_month_paid = guest_payments.filter(
            status='paid', paid_at__gte=month_start
        ).aggregate(s=Sum('amount'))['s'] or 0
        # Деньги мимо сервиса (гость платит владельцу напрямую) — отдельно от
        # того, что сервис реально провёл через себя, но всё равно доход
        # владельца, поэтому нужен и в общей (combined) сумме ниже.
        manual_bookings_total = manual_bookings.aggregate(s=Sum('total_price'))['s'] or 0
        manual_bookings_this_month = manual_bookings.filter(
            created_at__gte=month_start
        ).aggregate(s=Sum('total_price'))['s'] or 0

        revenue = {
            'total_paid': total_paid,
            'this_month_paid': this_month_paid,
            'pending_amount': guest_payments.filter(status='pending').aggregate(s=Sum('amount'))['s'] or 0,
            'manual_bookings_total': manual_bookings_total,
            'manual_bookings_this_month': manual_bookings_this_month,
            # Общий доход владельца (через сервис + вручную добавленные брони
            # со своих лидов) — для переключателя на фронте "вся выручка" vs
            # "только через сервис".
            'total_combined': total_paid + manual_bookings_total,
            'this_month_combined': this_month_paid + manual_bookings_this_month,
            # Комиссия по ручным броням — только для отчётности. Баланс сейчас
            # используется исключительно для оплаты тарифа платформы;
            # взаиморасчёт по этой комиссии ведётся вручную, по договору с
            # конкретным владельцем, и не автоматизирован — см.
            # payments.services.record_manual_booking_commission.
            'commission_from_manual_bookings': Payment.objects.filter(
                user=user, payment_type='manual', status='paid'
            ).aggregate(s=Sum('commission'))['s'] or 0,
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

        user = request.user.effective_owner
        today = timezone.now().date()
        horizon = today + timedelta(days=days)

        bookings_qs = Booking.objects.filter(
            Q(unit__hotel__user=user) | Q(unit__owner=user),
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