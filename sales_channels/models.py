# sales_channels/models.py
"""
Скелет интеграции с внешними каналами продаж (Яндекс.Путешествия и т.п.).
По аналогии с payments.PaymentProvider/PaymentHandler, но с поправкой:
у платежей провайдер один на всю платформу, а у канала продаж — свои
учётные данные у каждого владельца (у каждого свой личный кабинет и ID
объекта размещения в конкретном канале).
"""

from django.db import models


class SalesChannel(models.Model):
    """Общеплатформенный справочник типов каналов продаж."""
    name = models.CharField(max_length=100, verbose_name='Название канала')
    slug = models.SlugField(max_length=50, unique=True, verbose_name='Идентификатор')
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    handler_class = models.CharField(
        max_length=255, blank=True, null=True,
        verbose_name='Класс-обработчик',
        help_text='Например: sales_channels.handlers.YandexTravelHandler'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'sales_channels'
        verbose_name = 'Канал продаж'
        verbose_name_plural = 'Каналы продаж'
        ordering = ['name']

    def __str__(self):
        return self.name


class ChannelConnection(models.Model):
    """Подключение конкретного владельца к каналу продаж — свои учётные данные."""
    user = models.ForeignKey(
        'accounts.User', on_delete=models.CASCADE, related_name='channel_connections',
        verbose_name='Владелец'
    )
    channel = models.ForeignKey(
        SalesChannel, on_delete=models.CASCADE, related_name='connections',
        verbose_name='Канал'
    )
    credentials = models.JSONField(
        default=dict, blank=True, verbose_name='Учётные данные',
        help_text='API-ключи и прочие параметры доступа, свои у канала'
    )
    external_property_id = models.CharField(
        max_length=255, blank=True, null=True,
        verbose_name='ID объекта размещения в канале'
    )
    webhook_secret = models.CharField(
        max_length=64, unique=True, editable=False, db_index=True,
        verbose_name='Секрет вебхука',
        help_text='Генерируется автоматически при создании подключения. НЕ совпадает с '
                   'User.public_key (тот встраивается в публичный скрипт виджета бронирования — '
                   'не секрет по дизайну) — сообщается только настоящему каналу продаж при '
                   'настройке его исходящего вебхука. См. sales_channels.webhooks.channel_webhook.'
    )
    is_active = models.BooleanField(default=True, verbose_name='Активно')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'channel_connections'
        verbose_name = 'Подключение канала продаж'
        verbose_name_plural = 'Подключения каналов продаж'
        unique_together = ('user', 'channel')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.username} — {self.channel.name}'

    def save(self, *args, **kwargs):
        if not self.webhook_secret:
            import uuid
            self.webhook_secret = uuid.uuid4().hex
        super().save(*args, **kwargs)


class UnitChannelMapping(models.Model):
    """Какая единица выгружается в какой канал и под каким там ID."""
    connection = models.ForeignKey(
        ChannelConnection, on_delete=models.CASCADE, related_name='unit_mappings',
        verbose_name='Подключение'
    )
    unit = models.ForeignKey(
        'units.Unit', on_delete=models.CASCADE, related_name='channel_mappings',
        verbose_name='Единица'
    )
    external_unit_id = models.CharField(max_length=255, blank=True, null=True, verbose_name='ID номера в канале')
    external_rate_id = models.CharField(max_length=255, blank=True, null=True, verbose_name='ID тарифа в канале')
    is_active = models.BooleanField(default=True, verbose_name='Синхронизация включена')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'unit_channel_mappings'
        verbose_name = 'Связь единицы с каналом'
        verbose_name_plural = 'Связи единиц с каналами'
        unique_together = ('connection', 'unit')

    def __str__(self):
        return f'{self.unit.name} → {self.connection.channel.name}'
