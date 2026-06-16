from django.core.management.base import BaseCommand
from django.core.management import call_command
from accounts.models import Tariff


class Command(BaseCommand):
    help = 'Reset all data and seed tariffs'

    def handle(self, *args, **options):
        # Удаляем все тарифы
        count = Tariff.objects.count()
        Tariff.objects.all().delete()
        self.stdout.write(f'🗑️ Removed {count} tariffs')

        # Запускаем seed
        call_command('seed_tariffs')