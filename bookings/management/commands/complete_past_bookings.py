from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.tz import local_today
from bookings.models import Booking


class Command(BaseCommand):
    """
    Переводит подтверждённые брони с прошедшей датой выезда в статус
    completed. Не трогает pending (неоднозначный кейс — не наш вызов решать)
    и не трогает брони, для которых check_out уже отработал через
    POST /bookings/{id}/check_out/ (тот action переводит в completed сразу,
    не дожидаясь этой команды). Ежедневный запуск — через Celery Beat (см.
    bookings.tasks.complete_past_bookings, расписание — CELERY_BEAT_SCHEDULE
    в innos/settings.py); саму команду по-прежнему можно вызвать и вручную
    для отладки.

    "Прошедшая дата выезда" считается в часовом поясе КОНКРЕТНОГО объекта
    размещения (Unit.get_effective('timezone')), не в UTC и не в глобальном
    TIME_ZONE — брони разных отелей одного владельца могут физически быть в
    разных часовых поясах (см. core.tz.local_today). Поэтому единым
    queryset.update() не обойтись — фильтр по check_out ниже только грубо
    отсекает кандидатов (с суточным запасом на случай, если по UTC ещё
    вчера, а в часовом поясе объекта уже сегодня), точное решение — по
    каждой брони отдельно.

    Брони с остатком к оплате (Booking.get_amount_due() > 0) пропускаются —
    не завершаем автоматически то, что гость не до конца оплатил, владелец
    должен решить сам (дособрать оплату/договориться/отменить вручную).

    Для ручных броней (is_manual=True) здесь же начисляется долг по
    сервисному сбору — от финальной total_price ровно в момент перехода в
    completed (та же точка, что и у ручного POST /bookings/{id}/check_out/,
    см. payments.services.accrue_manual_booking_service_fee_debt).

    Заодно проставляет фактическое заселение/выселение (actual_check_in_at/
    actual_check_out_at), как и ручной POST /bookings/{id}/check_out/ — если
    владелец не отметил заселение сам (забыл на ресепшене), задним числом
    проставляется и оно, тем же таймштампом, что и выселение: раз бронь
    дожила до отъезда, заселение фактически было, штамп лишь фиксирует это
    постфактум.
    """
    help = 'Переводит брони с прошедшей датой выезда в статус completed'

    def handle(self, *args, **options):
        utc_upper_bound = timezone.now().date() + timedelta(days=1)
        candidates = Booking.objects.filter(
            status='confirmed', check_out__lte=utc_upper_bound
        ).select_related('unit', 'unit__hotel', 'unit__hotel__user', 'unit__owner')

        now = timezone.now()
        to_complete = [
            booking for booking in candidates
            if booking.check_out <= local_today(booking.unit.get_effective('timezone'))
            and booking.get_amount_due() <= 0
        ]
        for booking in to_complete:
            booking.status = 'completed'
            if not booking.actual_check_in_at:
                booking.actual_check_in_at = now
            booking.actual_check_out_at = now
        Booking.objects.bulk_update(
            to_complete, ['status', 'actual_check_in_at', 'actual_check_out_at']
        )

        from payments.services import accrue_manual_booking_service_fee_debt
        for booking in to_complete:
            if booking.is_manual:
                accrue_manual_booking_service_fee_debt(booking)

        self.stdout.write(self.style.SUCCESS(f'Завершено броней: {len(to_complete)}'))
