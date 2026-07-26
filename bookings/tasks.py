# bookings/tasks.py
"""
Celery-обёртки над management-командами — расписание в
innos.settings.CELERY_BEAT_SCHEDULE. Сама логика остаётся в командах (их
по-прежнему можно вызывать вручную/из другого cron), задача только
триггерит её по расписанию через Celery Beat.
"""
from celery import shared_task
from django.core.management import call_command


@shared_task
def complete_past_bookings():
    call_command('complete_past_bookings')


@shared_task
def expire_unpaid_bookings():
    call_command('expire_unpaid_bookings')
