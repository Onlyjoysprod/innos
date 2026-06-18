from django.core.management.base import BaseCommand
from accounts.models import Tariff, User, Transaction
from hotels.models import Hotel, Room, Service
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

        # 3. Создаём тестового пользователя с отелем, номерами и услугами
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
        """Создание тестового пользователя с отелем, номерами и услугами"""
        username = 'test'
        email = 'test@example.com'
        password = 'test'

        # Создаём пользователя, если его нет
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'password': 'test'  # Временный пароль
            }
        )

        if created:
            # Устанавливаем пароль правильно
            user.set_password(password)

            # Назначаем бесплатный тариф
            tariff = Tariff.objects.get(name='Бесплатный')
            user.tariff = tariff
            user.company_name = 'Тестовая компания'
            user.phone = '+7 999 123-45-67'
            user.save()

            # Добавляем начальный баланс
            Transaction.objects.create(
                user=user,
                amount=1000,
                transaction_type='deposit',
                description='Начальный баланс для тестирования'
            )

            self.stdout.write(self.style.SUCCESS(f'  ✅ Test user created: {username} (password: {password})'))

            # Создаём отель для тестового пользователя
            hotel = Hotel.objects.create(
                user=user,
                name='Тестовый отель',
                description='Отличный отель для тестирования API',
                address='ул. Тестовая, д. 1',
                city='Москва',
                country='Россия',
                phone='+7 999 111-22-33',
                email='hotel@test.com',
                website='https://test-hotel.com',
                is_active=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Hotel created: {hotel.name}'))

            # Создаём номера
            room1 = Room.objects.create(
                hotel=hotel,
                name='Люкс',
                description='Просторный номер с видом на город',
                price_per_night=15000,
                capacity=2,
                is_available=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Room created: {room1.name}'))

            room2 = Room.objects.create(
                hotel=hotel,
                name='Стандарт',
                description='Уютный номер для двоих',
                price_per_night=8000,
                capacity=2,
                is_available=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Room created: {room2.name}'))

            room3 = Room.objects.create(
                hotel=hotel,
                name='Эконом',
                description='Бюджетный вариант для командировок',
                price_per_night=4000,
                capacity=1,
                is_available=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Room created: {room3.name}'))

            # Создаём услуги
            service1 = Service.objects.create(
                hotel=hotel,
                name='Завтрак',
                description='Шведский стол с 8:00 до 11:00',
                price=500,
                is_active=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Service created: {service1.name}'))

            service2 = Service.objects.create(
                hotel=hotel,
                name='Wi-Fi',
                description='Бесплатный высокоскоростной интернет',
                price=0,
                is_active=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Service created: {service2.name}'))

            service3 = Service.objects.create(
                hotel=hotel,
                name='Спа-центр',
                description='Сауна, бассейн, массажный кабинет',
                price=3000,
                is_active=True
            )
            self.stdout.write(self.style.SUCCESS(f'  ✅ Service created: {service3.name}'))

            # Привязываем услуги к номерам (через промежуточную модель RoomService)
            from hotels.models import RoomService

            # Люкс + все услуги
            RoomService.objects.create(room=room1, service=service1, is_available=True)
            RoomService.objects.create(room=room1, service=service2, is_available=True)
            RoomService.objects.create(room=room1, service=service3, is_available=True)

            # Стандарт + завтрак и Wi-Fi
            RoomService.objects.create(room=room2, service=service1, is_available=True)
            RoomService.objects.create(room=room2, service=service2, is_available=True)

            # Эконом + только Wi-Fi
            RoomService.objects.create(room=room3, service=service2, is_available=True)

            self.stdout.write(self.style.SUCCESS('  ✅ Room services linked successfully!'))

        else:
            self.stdout.write(self.style.WARNING(f'  ⚠️ Test user already exists: {username}'))
            # Если пользователь уже существует, проверим, есть ли у него отель
            if not Hotel.objects.filter(user=user).exists():
                self.stdout.write(
                    self.style.WARNING('  ⚠️ User exists but has no hotel. Create one manually or run reset_db.'))