from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User


class Command(BaseCommand):
    """
    Проверяет истекающие и только что истёкшие подписки пользователей.
    Не отвечает за саму блокировку (она вычисляется на лету через
    User.has_active_subscription() и core.permissions.HasActiveSubscription) —
    только за уведомления. Рассчитан на ежедневный запуск через внешний cron:

        0 3 * * * /path/to/venv/bin/python manage.py check_subscriptions
    """
    help = 'Уведомляет о скоро истекающих и только что истёкших подписках'

    WARNING_DAYS_BEFORE = 3

    def handle(self, *args, **options):
        now = timezone.now()
        soon = now + timedelta(days=self.WARNING_DAYS_BEFORE)

        expiring_soon = User.objects.filter(
            subscription_expires_at__gt=now,
            subscription_expires_at__lte=soon,
        )
        just_expired = User.objects.filter(
            subscription_expires_at__lte=now,
            subscription_expires_at__gt=now - timedelta(days=1),
        )

        for user in expiring_soon:
            self.stdout.write(
                f'⏰ Подписка пользователя {user.username} истекает {user.subscription_expires_at}'
            )
            # TODO: send_mail(...) когда будет настроен production email-backend

        for user in just_expired:
            self.stdout.write(self.style.WARNING(
                f'❄️ Подписка пользователя {user.username} истекла, аккаунт заморожен'
            ))
            # TODO: send_mail(...) когда будет настроен production email-backend

        self.stdout.write(self.style.SUCCESS(
            f'Проверено: {expiring_soon.count()} скоро истекают, {just_expired.count()} только что истекли'
        ))
