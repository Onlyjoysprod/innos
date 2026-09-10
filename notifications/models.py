# notifications/models.py

from django.db import models


class Notification(models.Model):
    """
    In-app уведомление конкретному пользователю (владельцу или менеджеру).
    Кто и когда получает уведомление — решается в notifications/services.py
    (notify_owner/notify_unit_stakeholders), сама модель — просто инбокс.
    """
    CATEGORY_CHOICES = [
        ('booking', 'Бронирования'),
        ('payment', 'Оплаты'),
        ('subscription', 'Подписка'),
    ]
    EVENT_CHOICES = [
        ('booking_created', 'Бронь создана'),
        ('booking_confirmed', 'Бронь подтверждена'),
        ('booking_canceled', 'Бронь отменена'),
        ('payment_received', 'Получена оплата от гостя'),
        ('subscription_payment_received', 'Оплата подписки/баланса прошла'),
        ('subscription_expiring', 'Подписка скоро истекает'),
        ('subscription_expired', 'Подписка истекла'),
        ('subscription_autorenew_failed', 'Автопродление не удалось (недостаточно средств)'),
        ('subscription_autorenew_debt_limit', 'Автопродление отключено (долг достиг лимита)'),
    ]

    recipient = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='notifications', verbose_name='Получатель'
    )
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, verbose_name='Категория')
    event_type = models.CharField(max_length=40, choices=EVENT_CHOICES, verbose_name='Тип события')
    title = models.CharField(max_length=255, verbose_name='Заголовок')
    body = models.TextField(blank=True, verbose_name='Текст')
    data = models.JSONField(
        default=dict, blank=True, verbose_name='Данные',
        help_text='Структурированный payload для фронта (id брони/юнита и т.п.) — для deep-link, без парсинга текста'
    )
    is_read = models.BooleanField(default=False, verbose_name='Прочитано')
    read_at = models.DateTimeField(null=True, blank=True, verbose_name='Прочитано в')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        db_table = 'notifications'
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['recipient', 'is_read']),
        ]

    def __str__(self):
        return f'{self.recipient.username}: {self.title}'

    def mark_read(self):
        if self.is_read:
            return
        from django.utils import timezone
        self.is_read = True
        self.read_at = timezone.now()
        self.save(update_fields=['is_read', 'read_at'])
