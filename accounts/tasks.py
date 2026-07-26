# accounts/tasks.py
"""Celery-обёртка над management-командой — см. bookings/tasks.py."""
from celery import shared_task
from django.core.management import call_command


@shared_task
def check_subscriptions():
    call_command('check_subscriptions')
