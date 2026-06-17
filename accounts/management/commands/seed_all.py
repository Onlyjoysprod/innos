from django.core.management.base import BaseCommand
from accounts.models import Tariff, User, Transaction
from django.contrib.auth import get_user_model

User = get_user_model()


class Command(BaseCommand):
    help = 'Seed all initial data for the application'

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING('🌱 Seeding all data...'))

        # 1. Создаём тарифы
        self.seed_tariffs()

        # 2. Создаём суперпользователя (если его нет)
        self.seed_superuser()

        # 3. Создаём тестового пользователя
        self.seed_test_user()

        self.stdout.write(self.style.SUCCESS('✅ All data seeded successfully!'))

    def seed_tariffs(self):
        """Создание тарифов"""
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
                self.stdout.write(self.style.SUCCESS(f'  ✅ Tariff created: {tariff.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'  ⚠️ Tariff already exists: {tariff.name}'))

        self.stdout.write(self.style.SUCCESS(f'  📊 {created_count} tariffs created'))

    def seed_superuser(self):
        """Создание суперпользователя"""
        username = 'kujaku'
        email = 'kujaku@yandex.ru'
        password = 'ggmgpy'

        if not User.objects.filter(username=username).exists():
            User.objects.create_superuser(
                username=username,
                email=email,
                password=password
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Superuser created: {username} (password: {password})'))
        else:
            self.stdout.write(self.style.WARNING(f'  ⚠️ Superuser already exists: {username}'))

    def seed_test_user(self):
        """Создание тестового пользователя"""
        username = 'test'
        email = 'test@example.com'
        password = 'test'

        if not User.objects.filter(username=username).exists():
            # Берём бесплатный тариф
            tariff = Tariff.objects.get(name='Бесплатный')

            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                tariff=tariff,
                company_name='Тестовая компания',
                phone='+7 999 123-45-67'
            )

            # Добавляем начальный баланс
            Transaction.objects.create(
                user=user,
                amount=1000,
                transaction_type='deposit',
                description='Начальный баланс для тестирования'
            )

            self.stdout.write(self.style.SUCCESS(f'  ✅ Test user created: {username} (password: {password})'))
        else:
            self.stdout.write(self.style.WARNING(f'  ⚠️ Test user already exists: {username}'))