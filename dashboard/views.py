# dashboard/views.py

from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from datetime import datetime, timedelta
from django.db.models import Sum, Count
from django.utils import timezone
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes

from services.models import Service
from bookings.models import Booking
from bookings.serializers import BookingSerializer
from payments.models import Payment
from core.permissions import (
    get_effective_hotels_queryset, get_effective_units_queryset, resolve_owner_for_write, get_effective_owner,
)
from core.tz import local_today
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
            raise ValidationError({'detail': _('Необходимо указать start_date и end_date')})

        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError({'detail': _('Неверный формат даты, используйте YYYY-MM-DD')})

        if end_date < start_date:
            raise ValidationError({'detail': _('end_date должен быть >= start_date')})

        # get_accessible_units() уже учитывает ограниченный доступ менеджера
        # (см. accounts.models.User.get_accessible_units) — группируем по
        # юнитам, а не по отелям целиком, чтобы корректно показать и случай
        # точечного доступа к одной единице внутри отеля, к которому у
        # менеджера нет доступа на уровне всего отеля.
        accessible_units = get_effective_units_queryset(request).filter(is_active=True)
        result = {}

        # ---------- Отели и их единицы ----------
        if obj_type is None or obj_type == 'hotel':
            hotel_units_qs = accessible_units.filter(hotel__isnull=False).select_related('hotel')
            if hotel_id:
                hotel_units_qs = hotel_units_qs.filter(hotel_id=hotel_id)

            unit_ids = list(hotel_units_qs.values_list('id', flat=True))

            bookings_unit = Booking.objects.filter(
                unit_id__in=unit_ids,
                status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
                check_in__lt=end_date,
                check_out__gt=start_date
            )

            bookings_by_unit = {}
            for b in bookings_unit:
                bookings_by_unit.setdefault(b.unit_id, []).append(b)

            hotels_map = {}
            for unit in hotel_units_qs:
                hotel = unit.hotel
                hotel_entry = hotels_map.setdefault(hotel.id, {'id': hotel.id, 'name': hotel.name, 'units': []})
                availability = self._compute_availability(
                    bookings_by_unit.get(unit.id, []),
                    start_date,
                    end_date
                )
                hotel_entry['units'].append({
                    'id': unit.id,
                    'name': unit.name,
                    'availability': availability
                })
            result['hotels'] = list(hotels_map.values())

        # ---------- Самостоятельные единицы (без отеля) ----------
        if obj_type is None or obj_type == 'standalone':
            standalone_qs = accessible_units.filter(hotel__isnull=True)

            standalone_ids = standalone_qs.values_list('id', flat=True)

            bookings_standalone = Booking.objects.filter(
                unit_id__in=standalone_ids,
                status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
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

    @extend_schema(
        parameters=[
            OpenApiParameter(
                'days', OpenApiTypes.INT, OpenApiParameter.QUERY, required=False,
                description='Горизонт для warnings.unpriced_units и (только если month не передан) '
                            'occupancy — дней вперёд от сегодня. По умолчанию 30.',
            ),
            OpenApiParameter(
                'month', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                description='YYYY-MM — календарный месяц для revenue.manual_bookings_this_month/'
                            'service_fee_collected_this_month (по paid_at брони), bookings_this_month '
                            '(по created_at) и occupancy (занятость за этот месяц целиком вместо '
                            'горизонта "сегодня + days"). Без параметра — режим "за всё время": revenue.'
                            '*_this_month/bookings_this_month берут текущий календарный месяц, а occupancy — '
                            'прежнее скользящее окно от сегодня на days дней вперёд. На остальные поля '
                            '(subscription/counts/bookings/warnings/revenue.amount_due_total) не влияет — '
                            'они всегда «текущее состояние».',
            ),
        ],
        responses=DashboardStatsSerializer,
    )
    @action(detail=False, methods=['get'], url_path='stats')
    def stats(self, request):
        """
        Общая сводка для владельца: статус подписки, счётчики объектов,
        брони по статусам, выручка от гостей (без учёта оплаты подписки),
        занятость и предупреждение о непроставленных ценах на ближайшие
        days дней (по умолчанию 30).

        Параметр month (опционально, YYYY-MM) — за какой календарный месяц
        считать revenue.manual_bookings_this_month/service_fee_collected_this_month,
        bookings_this_month (по created_at) и occupancy (занятость за этот
        месяц целиком). Без параметра — режим "за всё время": *_this_month
        берут текущий календарный месяц, а occupancy — прежнее скользящее
        окно "сегодня + days дней вперёд". На остальные поля не влияет —
        subscription/counts/bookings/warnings/revenue.amount_due_total
        всегда «текущее состояние».
        """
        try:
            horizon_days = int(request.query_params.get('days', 30))
        except ValueError:
            raise ValidationError({'detail': _('days должен быть целым числом')})
        if horizon_days <= 0:
            raise ValidationError({'detail': _('days должен быть положительным числом')})

        now = timezone.now()
        month_param = request.query_params.get('month')
        if month_param:
            try:
                parsed_month = datetime.strptime(month_param, '%Y-%m')
            except ValueError:
                raise ValidationError({'detail': _('Неверный формат month, используйте YYYY-MM')})
            month_start = timezone.make_aware(parsed_month) if timezone.is_naive(parsed_month) else parsed_month
        else:
            # Без параметра — прежнее поведение: текущий календарный месяц.
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month_start = (
            month_start.replace(year=month_start.year + 1, month=1) if month_start.month == 12
            else month_start.replace(month=month_start.month + 1)
        )

        # В отличие от списков ниже (которые для суперпользователя без
        # X-Act-As-User корректно пусты), эта сводка требует конкретного
        # владельца — user.tariff/balance/subscription_expires_at и т.д.
        # не имеют смысла для None, поэтому здесь заголовок обязателен.
        user = resolve_owner_for_write(request)
        accessible_units = get_effective_units_queryset(request)

        counts = {
            'hotels': get_effective_hotels_queryset(request).count(),
            'units': accessible_units.count(),
            # Услуги владельца не привязаны к конкретному отелю/юниту напрямую
            # (см. services.Service) — счётчик общий для аккаунта, без
            # ограничения менеджера по отелям/юнитам.
            'services': Service.objects.filter(user=user).count(),
        }

        bookings_qs = Booking.objects.filter(unit__in=accessible_units)
        counts_by_status = {
            row['status']: row['count']
            for row in bookings_qs.values('status').annotate(count=Count('id'))
        }
        booking_counts = {
            'total': bookings_qs.count(),
            'awaiting_payment': counts_by_status.get('awaiting_payment', 0),
            'pending': counts_by_status.get('pending', 0),
            'confirmed': counts_by_status.get('confirmed', 0),
            'canceled': counts_by_status.get('canceled', 0),
            'completed': counts_by_status.get('completed', 0),
        }

        # Брони, СОЗДАННЫЕ в указанном месяце (created_at, а не check_in) —
        # та же семантика "события в месяце", что и revenue.*_this_month
        # (paid_at) ниже; заезды за месяц (check_in) — другой разрез,
        # понадобится отдельным параметром, если фронту потребуется.
        bookings_this_month_qs = bookings_qs.filter(created_at__gte=month_start, created_at__lt=next_month_start)
        counts_by_status_month = {
            row['status']: row['count']
            for row in bookings_this_month_qs.values('status').annotate(count=Count('id'))
        }
        bookings_this_month_counts = {
            'total': bookings_this_month_qs.count(),
            'awaiting_payment': counts_by_status_month.get('awaiting_payment', 0),
            'pending': counts_by_status_month.get('pending', 0),
            'confirmed': counts_by_status_month.get('confirmed', 0),
            'canceled': counts_by_status_month.get('canceled', 0),
            'completed': counts_by_status_month.get('completed', 0),
        }

        # Доход ВЛАДЕЛЬЦА — оплата проживания напрямую (payment_type=manual,
        # см. payments.services.record_manual_booking_payment/
        # record_additional_manual_payment). Платформа стоимость проживания
        # вообще не касается — эти деньги всегда между гостем и владельцем
        # напрямую, независимо от того, создана бронь вручную или через
        # виджет (is_manual здесь ни при чём).
        manual_payments = Payment.objects.filter(user=user, payment_type='manual')
        manual_revenue = self._revenue_breakdown(manual_payments, month_start, next_month_start)

        # Сервисный сбор ПЛАТФОРМЫ (payment_type=service_fee) — это НЕ доход
        # владельца, а собственная выручка сервиса, оплаченная гостем через
        # виджет за сам факт бронирования. Показываем отдельно, намеренно не
        # складывая с доходом владельца выше — это два разных, не связанных
        # друг с другом источника денег.
        service_fee_payments = Payment.objects.filter(user=user, payment_type='service_fee')
        service_fee_revenue = self._revenue_breakdown(service_fee_payments, month_start, next_month_start)
        service_fee_pending = service_fee_payments.filter(status='pending').aggregate(s=Sum('amount'))['s'] or 0

        # Остаток к оплате по всем ДЕЙСТВУЮЩИМ бронях (не canceled) — «живая»
        # текущая сумма, не зависит от month. get_amount_due() — Python-метод
        # (не чистый SQL Sum), поэтому агрегируем тем же способом, что и
        # occupied_unit_nights ниже — циклом по queryset на Python-стороне.
        amount_due_total = sum(
            b.get_amount_due() for b in bookings_qs.exclude(status='canceled')
        )

        revenue = {
            'manual_bookings_gross_total': manual_revenue['gross_total'],
            'manual_bookings_gross_this_month': manual_revenue['gross_this_month'],
            'manual_bookings_refunded_total': manual_revenue['refunded_total'],
            'manual_bookings_refunded_this_month': manual_revenue['refunded_this_month'],
            'manual_bookings_total': manual_revenue['net_total'],
            'manual_bookings_this_month': manual_revenue['net_this_month'],
            'service_fee_gross_total': service_fee_revenue['gross_total'],
            'service_fee_gross_this_month': service_fee_revenue['gross_this_month'],
            'service_fee_refunded_total': service_fee_revenue['refunded_total'],
            'service_fee_refunded_this_month': service_fee_revenue['refunded_this_month'],
            'service_fee_collected': service_fee_revenue['net_total'],
            'service_fee_collected_this_month': service_fee_revenue['net_this_month'],
            'service_fee_pending': service_fee_pending,
            'amount_due_total': amount_due_total,
            'currency': user.currency,
        }

        expires_at = user.subscription_expires_at
        days_remaining = max((expires_at - now).days, 0) if expires_at else None

        # ---------- Занятость и предупреждение о непроставленных ценах ----------
        today = now.date()
        horizon_end = today + timedelta(days=horizon_days)  # исключая (как в upcoming/calendar)
        active_units = accessible_units.filter(is_active=True)
        unit_count = active_units.count()

        # occupancy — единственное поле сводки, которое ПОДСТРАИВАЕТСЯ под month:
        # передан ?month= — считаем занятость за этот календарный месяц целиком
        # (period_start/period_end), а не за горизонт "сегодня + days" — иначе для
        # прошлого/будущего месяца процент занятости не имел бы смысла. Без month
        # (режим "за всё время" на фронте) — прежнее поведение, скользящее окно от
        # сегодня на horizon_days вперёд. warnings ниже НАМЕРЕННО month не учитывает —
        # это всегда "цены на ближайшее будущее", отдельный смысл, см. docstring.
        if month_param:
            occupancy_period_start = month_start.date()
            occupancy_period_end = next_month_start.date()
            occupancy_period_days = (occupancy_period_end - occupancy_period_start).days
        else:
            occupancy_period_start = today
            occupancy_period_end = horizon_end
            occupancy_period_days = horizon_days

        total_unit_nights = unit_count * occupancy_period_days
        occupied_bookings = Booking.objects.filter(
            unit__in=active_units, status__in=['awaiting_payment', 'pending', 'confirmed', 'completed'],
            check_in__lt=occupancy_period_end, check_out__gt=occupancy_period_start,
        )
        occupied_unit_nights = sum(
            (min(b.check_out, occupancy_period_end) - max(b.check_in, occupancy_period_start)).days
            for b in occupied_bookings
        )
        occupancy = {
            'percent': round(occupied_unit_nights / total_unit_nights * 100, 1) if total_unit_nights else 0.0,
            'occupied_unit_nights': occupied_unit_nights,
            'total_unit_nights': total_unit_nights,
            'horizon_days': occupancy_period_days,
        }

        from bookings.utils import get_units_without_full_price_coverage
        unpriced_units = get_units_without_full_price_coverage(
            active_units, today, horizon_end - timedelta(days=1)
        )
        warnings = {
            'unpriced_units': [{'id': u.id, 'name': u.name} for u in unpriced_units],
            'horizon_days': horizon_days,
        }

        data = {
            'subscription': {
                'tariff': user.tariff.plan.name if user.tariff else None,
                'is_active': user.has_active_subscription(),
                'expires_at': expires_at,
                'days_remaining': days_remaining,
                'auto_renew': user.auto_renew,
            },
            'balance': user.balance,
            'counts': counts,
            'bookings': booking_counts,
            'bookings_this_month': bookings_this_month_counts,
            'revenue': revenue,
            'occupancy': occupancy,
            'warnings': warnings,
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
            raise ValidationError({'detail': _('days должен быть целым числом')})
        if days <= 0:
            raise ValidationError({'detail': _('days должен быть положительным числом')})

        # "Сегодня" — в часовом поясе владельца (а не UTC/глобальный
        # TIME_ZONE). Дашборд агрегирует объекты владельца сразу по всем
        # его отелям — если они физически в разных часовых поясах, это
        # разумное упрощение для отчётного виджета (в отличие от
        # check_in/check_out/автовозврата, где важен часовой пояс именно
        # конкретного объекта, см. core.tz.local_today).
        owner = get_effective_owner(request)
        today = local_today(owner.timezone) if owner else timezone.now().date()
        horizon = today + timedelta(days=days)

        bookings_qs = Booking.objects.filter(
            unit__in=get_effective_units_queryset(request),
            status__in=['awaiting_payment', 'pending', 'confirmed'],
        )
        check_ins = bookings_qs.filter(check_in__gte=today, check_in__lte=horizon).order_by('check_in')
        check_outs = bookings_qs.filter(check_out__gte=today, check_out__lte=horizon).order_by('check_out')

        return Response({
            'check_ins': BookingSerializer(check_ins, many=True, context={'request': request}).data,
            'check_outs': BookingSerializer(check_outs, many=True, context={'request': request}).data,
        })

    def _revenue_breakdown(self, payments_qs, month_start, next_month_start):
        """
        gross/refunded/net (всего и за месяц) для одного потока платежей
        (manual или service_fee), переданного без фильтра по status —
        сама разбивка строится по датам, а не по текущему статусу, чтобы
        показатели за прошлый месяц не "плыли" задним числом, когда возврат
        случается позже, чем сама оплата.

        gross — всё когда-либо реально оплаченное (paid_at не пуст),
        независимо от того, был ли потом возврат (не важно, завершён он или
        всё ещё в processing) — по paid_at.

        refunded — Payment.refunded_amount, по refunded_at. Проставляется
        и для manual (частичный/полный возврат), и для service_fee (только
        полный, см. Payment.process_refund) — так что тут они считаются
        одинаково.

        net = gross - refunded. За "этот месяц" это НЕ "сколько из
        оплаченного тогда осталось сейчас" (то бы плыло), а "приток минус
        отток за месяц" (кассовый метод) — оплата и возврат по одному и
        тому же платежу могут попасть в net разных месяцев, если случились
        в разных календарных месяцах.
        """
        gross_total = payments_qs.filter(paid_at__isnull=False).aggregate(s=Sum('amount'))['s'] or 0
        gross_this_month = payments_qs.filter(
            paid_at__gte=month_start, paid_at__lt=next_month_start
        ).aggregate(s=Sum('amount'))['s'] or 0

        refunded_total = payments_qs.aggregate(s=Sum('refunded_amount'))['s'] or 0
        refunded_this_month = payments_qs.filter(
            refunded_at__gte=month_start, refunded_at__lt=next_month_start
        ).aggregate(s=Sum('refunded_amount'))['s'] or 0

        return {
            'gross_total': gross_total,
            'gross_this_month': gross_this_month,
            'refunded_total': refunded_total,
            'refunded_this_month': refunded_this_month,
            'net_total': gross_total - refunded_total,
            'net_this_month': gross_this_month - refunded_this_month,
        }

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