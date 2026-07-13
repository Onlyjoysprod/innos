# sales_channels/apps.py

from django.apps import AppConfig


class SalesChannelsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    # Переименовано из channels -> sales_channels, т.к. имя конфликтовало с
    # PyPI-пакетом django channels (WebSocket, см. notifications-приложение).
    # app_label меняется вместе с именем (channels -> sales_channels);
    # физические таблицы не затронуты — у моделей уже задан явный db_table.
    name = 'sales_channels'
    verbose_name = 'Каналы продаж'
