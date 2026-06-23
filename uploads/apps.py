# uploads/apps.py

from django.apps import AppConfig


class UploadsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'uploads'
    verbose_name = 'Загрузки'

    def ready(self):
        import uploads.signals  # noqa