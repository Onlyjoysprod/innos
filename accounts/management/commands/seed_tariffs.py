from django.core.management.base import BaseCommand
from accounts.models import Tariff


class Command(BaseCommand):
    help = 'Seed tariffs for the application'

    def handle(self, *args, **options):
        tariffs_data = [
            {
                'name': 'Бесплатный',
                'description': 'Базовый тариф для начала работы',
                'max_hotels': 1,
                'max_rooms': 10,
                'max_services': 20,
                'monthly_price': 0,
                'is_active': True,
            },
            {
                'name': 'Базовый',
                'description': 'Для небольших отелей',
                'max_hotels': 5,
                'max_rooms': 50,
                'max_services': 100,
                'monthly_price': 499,
                'is_active': True,
            },
            {
                'name': 'Бизнес',
                'description': 'Для крупных сетей отелей',
                'max_hotels': 20,
                'max_rooms': 200,
                'max_services': 500,
                'monthly_price': 1499,
                'is_active': True,
            },
        ]

        created_count = 0
        for tariff_data in tariffs_data:
            tariff, created = Tariff.objects.get_or_create(
                name=tariff_data['name'],
                defaults=tariff_data
            )
            if created:
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f'✅ Created tariff: {tariff.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'⚠️ Tariff already exists: {tariff.name}'))

        self.stdout.write(self.style.SUCCESS(f'\n✨ Successfully created {created_count} new tariffs'))