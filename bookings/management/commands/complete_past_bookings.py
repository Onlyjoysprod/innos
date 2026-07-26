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
    """
    help = 'Переводит брони с прошедшей датой выезда в статус completed'

    def handle(self, *args, **options):
        utc_upper_bound = timezone.now().date() + timedelta(days=1)
        candidates = Booking.objects.filter(
            status='confirmed', check_out__lte=utc_upper_bound
        ).select_related('unit', 'unit__hotel', 'unit__hotel__user', 'unit__owner')

        completed_ids = [
            booking.id for booking in candidates
            if booking.check_out <= local_today(booking.unit.get_effective('timezone'))
        ]
        updated = Booking.objects.filter(id__in=completed_ids).update(status='completed')
        self.stdout.write(self.style.SUCCESS(f'Завершено броней: {updated}'))
