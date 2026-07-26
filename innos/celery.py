# innos/celery.py
"""
Точка входа Celery-приложения — общая для worker'а (celery -A innos worker)
и планировщика (celery -A innos beat, расписание — CELERY_BEAT_SCHEDULE в
settings.py). Раньше периодические команды (complete_past_bookings,
expire_unpaid_bookings, check_subscriptions) были рассчитаны на внешний
cron, которого по факту нигде не было настроено — теперь их вызывают
Celery-задачи (см. bookings/tasks.py, accounts/tasks.py) по этому
расписанию, единообразно и с обычными для очереди задач ретраями/логами.
"""
import os

from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'innos.settings')

app = Celery('innos')
# namespace='CELERY' — все настройки Celery в settings.py именуются с
# префиксом CELERY_ (CELERY_BROKER_URL и т.п.), чтобы не путаться с
# остальными settings.
app.config_from_object('django.conf:settings', namespace='CELERY')
# Подхватывает tasks.py из каждого INSTALLED_APPS автоматически — не нужно
# перечислять модули с задачами вручную.
app.autodiscover_tasks()
