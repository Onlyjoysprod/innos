from django.core.management.base import BaseCommand
from accounts.models import Tariff, User, Transaction
from django.contrib.auth import get_user_model

User = get_user_model()


class Command(BaseCommand):
    help = 'Clear all data except superuser'

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING('🗑️ Clearing all data...'))

        # Удаляем транзакции
        transaction_count = Transaction.objects.count()
        Transaction.objects.all().delete()
        self.stdout.write(f'  🗑️ Removed {transaction_count} transactions')

        # Удаляем всех пользователей (кроме суперпользователей)
        user_count = User.objects.filter(is_superuser=False).count()
        User.objects.filter(is_superuser=False).delete()
        self.stdout.write(f'  🗑️ Removed {user_count} users')

        # Удаляем тарифы
        tariff_count = Tariff.objects.count()
        Tariff.objects.all().delete()
        self.stdout.write(f'  🗑️ Removed {tariff_count} tariffs')

        self.stdout.write(self.style.SUCCESS('✅ All data cleared!'))