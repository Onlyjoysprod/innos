from django.core.management.base import BaseCommand
from django.db import connection
from django.contrib.auth import get_user_model

User = get_user_model()


class Command(BaseCommand):
    help = 'Clear all data from all tables (hard reset)'

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING('🗑️ Clearing all data...'))

        # Получаем список всех таблиц в правильном порядке
        tables = [
            # Bookings
            'booking_services',
            'booking_guests',
            'bookings',
            'guests',
            # Services
            'services',
            'room_services',
            'apartment_services',
            # Apartments
            'apartment_prices',
            'apartments',
            # Hotels
            'room_prices',
            'rooms',
            'hotels',
            # Accounts
            'transactions',
            'users',
            'tariffs',
            # Axes (django-axes)
            'axes_accesslog',
            'axes_accessattempt',
        ]

        with connection.cursor() as cursor:
            # 1. Удаляем все данные из таблиц
            for table in tables:
                try:
                    cursor.execute(f'TRUNCATE TABLE "{table}" CASCADE;')
                    self.stdout.write(f'  🗑️ Truncated {table}')
                except Exception as e:
                    self.stdout.write(f'  ⚠️ Could not truncate {table}: {e}')

            # 2. Сбрасываем все последовательности ID
            cursor.execute("""
                SELECT 'ALTER SEQUENCE ' || quote_ident(relname) || ' RESTART WITH 1;'
                FROM pg_class
                WHERE relkind = 'S'
                AND relname LIKE '%_id_seq';
            """)
            reset_count = 0
            for row in cursor.fetchall():
                try:
                    cursor.execute(row[0])
                    reset_count += 1
                except Exception:
                    pass
            self.stdout.write(f'  🔄 Reset {reset_count} ID sequences')

        # 3. Проверяем, что всё очистилось
        self.stdout.write(self.style.SUCCESS('✅ All data cleared!'))
        self.stdout.write(f'  📊 Users: {User.objects.count()}')