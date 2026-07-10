# rateplans/apps.py

from django.apps import AppConfig


class RateplansConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'rateplans'
    verbose_name = 'Тарифные планы'
