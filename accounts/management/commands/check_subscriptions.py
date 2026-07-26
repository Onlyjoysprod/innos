from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User
from rest_framework.exceptions import ValidationError


class Command(BaseCommand):
    """
    Проверяет истекающие и только что истёкшие подписки пользователей,
    и создаёт платёж на продление для тех, у кого включено автопродление.
    Не отвечает за саму блокировку (она вычисляется на лету через
    User.has_active_subscription() и core.permissions.HasActiveSubscription) —
    только за уведомления и запуск автопродления. Ежедневный запуск — через
    Celery Beat (см. accounts.tasks.check_subscriptions, расписание —
    CELERY_BEAT_SCHEDULE в innos/settings.py); саму команду по-прежнему
    можно вызвать и вручную для отладки.

    Автопродление создаёт Payment(payment_type='subscription') так же, как
    ручной вызов /api/tariffs/{id}/subscribe/ — реально спишет деньги только
    после подтверждения от платёжного провайдера (сейчас это заглушка
    TestPaymentHandler + вебхук). Настоящее списание "по сохранённой карте"
    без участия пользователя появится только вместе с реальным эквайрингом —
    это уже вопрос конкретного провайдера, а не этой команды.
    """
    help = 'Уведомляет об истекающих подписках и запускает автопродление'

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

        from notifications.services import notify_owner

        renewed, failed = 0, 0
        for user in expiring_soon:
            self.stdout.write(
                f'⏰ Подписка пользователя {user.username} истекает {user.subscription_expires_at}'
            )
            # TODO: send_mail(...) когда будет настроен production email-backend
            notify_owner(
                user, 'subscription', 'subscription_expiring',
                'Подписка скоро истекает',
                f'Ваша подписка истекает {user.subscription_expires_at:%d.%m.%Y}.',
            )

            if user.auto_renew and user.tariff_id and not user.tariff.is_trial:
                from payments.services import create_subscription_payment
                try:
                    create_subscription_payment(user, user.tariff)
                    renewed += 1
                    self.stdout.write(self.style.SUCCESS(
                        f'  🔁 Создан платёж на автопродление тарифа "{user.tariff.name}" для {user.username}'
                    ))
                except ValidationError as e:
                    failed += 1
                    self.stdout.write(self.style.ERROR(
                        f'  ⚠️ Не удалось создать автопродление для {user.username}: {e.detail}'
                    ))

        for user in just_expired:
            self.stdout.write(self.style.WARNING(
                f'❄️ Подписка пользователя {user.username} истекла, аккаунт заморожен'
            ))
            # TODO: send_mail(...) когда будет настроен production email-backend
            notify_owner(
                user, 'subscription', 'subscription_expired',
                'Подписка истекла',
                'Ваша подписка истекла, аккаунт заморожен. Оплатите тариф, чтобы продолжить работу.',
            )

        self.stdout.write(self.style.SUCCESS(
            f'Проверено: {expiring_soon.count()} скоро истекают, {just_expired.count()} только что истекли, '
            f'{renewed} автопродлений создано, {failed} не удалось'
        ))
