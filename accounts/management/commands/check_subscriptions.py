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

    Автопродление, в отличие от ручного /api/tariffs/{id}/subscribe/,
    списывает деньги ТОЛЬКО с баланса владельца и/или в долг (TariffDebt) —
    платёжных данных владельцев отелей платформа не хранит, а значит списать
    без их участия по карте физически не может. Баланс никогда не уходит в
    минус: create_subscription_payment(is_auto_renew=True) сначала списывает
    что можно с баланса, остаток (если баланса не хватило или он уже был 0)
    уходит в TariffDebt — БЕЗ проверки лимита на входе. Лимит проверяется
    здесь, постфактум: если совокупный долг владельца достиг лимита —
    автопродление отключается (auto_renew=False), чтобы долг не рос
    бесконечно у заброшенных аккаунтов; уведомление
    'subscription_autorenew_debt_limit'. Само истечение подписки
    обрабатывается just_expired-веткой ниже независимо от исхода автопродления.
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
                from payments.services import create_subscription_payment, get_total_outstanding_debt

                try:
                    create_subscription_payment(user, user.tariff, is_auto_renew=True)
                    renewed += 1
                    self.stdout.write(self.style.SUCCESS(
                        f'  🔁 Автопродление тарифа "{user.tariff.name}" для {user.username}'
                    ))
                    user.refresh_from_db(fields=['balance', 'tariff'])
                    if get_total_outstanding_debt(user) >= abs(user.tariff.negative_balance_limit):
                        user.auto_renew = False
                        user.save(update_fields=['auto_renew'])
                        self.stdout.write(self.style.WARNING(
                            f'  🛑 Автопродление отключено у {user.username} — долг достиг лимита'
                        ))
                        notify_owner(
                            user, 'subscription', 'subscription_autorenew_debt_limit',
                            'Автопродление отключено',
                            'Долг по тарифу платформы достиг допустимого лимита — автопродление '
                            'отключено, чтобы долг не рос дальше. Погасите долг и включите '
                            'автопродление заново.',
                        )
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
