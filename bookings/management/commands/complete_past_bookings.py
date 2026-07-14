from django.core.management.base import BaseCommand
from django.utils import timezone

from bookings.models import Booking


class Command(BaseCommand):
    """
    Переводит подтверждённые брони с прошедшей датой выезда в статус
    completed. Не трогает pending (неоднозначный кейс — не наш вызов решать)
    и не трогает брони, для которых check_out уже отработал через
    POST /bookings/{id}/check_out/ (тот action переводит в completed сразу,
    не дожидаясь этой команды). Рассчитана на ежедневный запуск через
    внешний cron, как accounts/management/commands/check_subscriptions.py:

        0 3 * * * /path/to/venv/bin/python manage.py complete_past_bookings
    """
    help = 'Переводит брони с прошедшей датой выезда в статус completed'

    def handle(self, *args, **options):
        today = timezone.now().date()
        updated = Booking.objects.filter(status='confirmed', check_out__lte=today).update(status='completed')
        self.stdout.write(self.style.SUCCESS(f'Завершено броней: {updated}'))
