import uuid
from django.core.validators import RegexValidator
from django.db import models
from django.db import transaction as db_transaction
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from datetime import timedelta

inn_validator = RegexValidator(
    regex=r'^\d{10}(\d{2})?$',
    message='ИНН должен содержать 10 цифр (юр. лицо) или 12 цифр (ИП)'
)


class Tariff(models.Model):
    """Тариф пользователя (отдельная строка на каждую пару план × длительность)"""
    name = models.CharField(max_length=100, verbose_name='Название тарифа')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')

    # Ограничения
    max_hotels = models.PositiveIntegerField(default=1, verbose_name='Максимум отелей')
    max_units = models.PositiveIntegerField(
        default=10,
        verbose_name='Максимум бронируемых единиц',
        help_text='Считает вместе номера отелей и самостоятельные единицы'
    )
    max_services = models.PositiveIntegerField(default=20, verbose_name='Максимум услуг')
    max_managers = models.PositiveIntegerField(
        default=0,
        verbose_name='Максимум менеджеров',
        help_text='Сколько сотрудников-менеджеров может завести владелец на этом тарифе'
    )

    # Дополнительные возможности
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Цена тарифа')
    duration_days = models.PositiveIntegerField(default=30, verbose_name='Длительность подписки (дней)')
    is_trial = models.BooleanField(default=False, verbose_name='Пробный тариф')
    is_for_all = models.BooleanField(
        default=True,
        verbose_name='Доступен для самостоятельного выбора',
        help_text='Если выключено — тариф скрыт из публичного списка и назначается вручную администратором'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tariffs'
        verbose_name = 'Тариф'
        verbose_name_plural = 'Тарифы'

    def __str__(self):
        return f"{self.name} (отелей: {self.max_hotels}, единиц: {self.max_units})"


class User(AbstractUser):
    """
    Кастомная модель пользователя (владелец отеля либо его сотрудник-менеджер)
    """
    ROLE_CHOICES = [
        ('owner', 'Владелец'),
        ('manager', 'Менеджер'),
    ]

    phone = models.CharField(max_length=20, blank=True, null=True, verbose_name='Телефон')
    company_name = models.CharField(max_length=255, blank=True, null=True, verbose_name='Название компании')

    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='owner', verbose_name='Роль')
    account_owner = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='staff_members',
        verbose_name='Владелец аккаунта (для сотрудника)',
        help_text='Заполняется только у менеджеров — чей это аккаунт по факту'
    )

    # Юридические/фискальные данные — нужны для чеков 54-ФЗ и реального эквайринга
    legal_name = models.CharField(
        max_length=500, blank=True, null=True,
        verbose_name='Юридическое название',
        help_text='Полное официальное наименование юр. лица/ИП (в отличие от торгового "Название компании")'
    )
    inn = models.CharField(
        max_length=12, blank=True, null=True, validators=[inn_validator], verbose_name='ИНН'
    )
    ogrn = models.CharField(max_length=15, blank=True, null=True, verbose_name='ОГРН/ОГРНИП')
    legal_address = models.CharField(max_length=500, blank=True, null=True, verbose_name='Юридический адрес')

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата регистрации')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата обновления')

    tariff = models.ForeignKey(
        Tariff,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Тариф',
        related_name='users'
    )

    subscription_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата окончания подписки'
    )
    auto_renew = models.BooleanField(
        default=False,
        verbose_name='Автопродление подписки',
        help_text='Если включено — при приближении срока окончания подписки '
                   'автоматически создаётся платёж на продление текущего тарифа'
    )

    # Поле баланса
    balance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Баланс'
    )

    platform_commission = models.ForeignKey(
        'payments.PlatformCommission',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name='Комиссия платформы',
        related_name='users'
    )

    # Добавляем публичный ключ для виджета
    public_key = models.CharField(
        max_length=64,
        unique=True,
        blank=True,
        null=True,
        verbose_name='Публичный ключ для виджета',
        db_index=True
    )

    class Meta:
        db_table = 'users'
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.username

    def has_active_subscription(self):
        return bool(self.subscription_expires_at and self.subscription_expires_at > timezone.now())

    @property
    def effective_owner(self):
        """
        Чей это аккаунт по факту: сам владелец, либо владелец аккаунта,
        если это менеджер. Менеджер не имеет собственного тарифа/баланса/
        подписки — вся работа с данными и проверка подписки должны идти
        через это свойство, а не напрямую через self.
        """
        return self.account_owner or self

    def generate_public_key(self):
        """Генерирует (перевыпускает) публичный ключ для виджета бронирования."""
        self.public_key = uuid.uuid4().hex
        self.save(update_fields=['public_key'])
        return self.public_key

    @property
    def avatar_url(self):
        upload = self.uploads.filter(media_type='image').first()
        return upload.file.url if upload and upload.file else None


class Transaction(models.Model):
    """
    Модель для хранения истории транзакций пользователя
    """
    TRANSACTION_TYPES = [
        ('deposit', 'Пополнение'),
        ('withdrawal', 'Списание'),
        ('subscription', 'Оплата тарифа'),
        ('refund', 'Возврат'),
        ('commission', 'Комиссия платформы'),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='transactions',
        verbose_name='Пользователь'
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Сумма'
    )
    transaction_type = models.CharField(
        max_length=20,
        choices=TRANSACTION_TYPES,
        verbose_name='Тип транзакции'
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='Описание'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания'
    )

    class Meta:
        db_table = 'transactions'
        verbose_name = 'Транзакция'
        verbose_name_plural = 'Транзакции'
        ordering = ['-created_at']  # Сначала новые

    def __str__(self):
        return f"{self.user.username} - {self.amount} ({self.get_transaction_type_display()})"

    def save(self, *args, **kwargs):
        """
        Переопределяем save для автоматического обновления баланса пользователя.

        Это единственное место, где меняется User.balance — вызывающий код
        (Payment._add_balance_to_user/_deduct_from_balance, admin) должен
        только создавать Transaction, а не менять baланс самостоятельно,
        иначе баланс задвоится (баг, который был здесь раньше).

        select_for_update() блокирует строку пользователя на время операции:
        без этого два одновременных изменения баланса (например вебхук
        оплаты и cron автопродления, сработавшие в одну секунду) могут
        потерять одно из них — оба прочитают один и тот же баланс, оба
        прибавят свою сумму к нему и один из результатов перезапишет другой.
        """
        if self.pk is None:  # Только для новых транзакций
            with db_transaction.atomic():
                user = User.objects.select_for_update().get(pk=self.user_id)
                if self.transaction_type in ['deposit', 'refund']:
                    user.balance += self.amount
                elif self.transaction_type in ['withdrawal', 'subscription', 'commission']:
                    user.balance -= self.amount
                user.save(update_fields=['balance'])
                self.user = user
                super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)


class EmailConfirmation(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='email_confirmation')
    token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed = models.BooleanField(default=False)

    def __str__(self):
        return f"Подтверждение для {self.user.username}"

    def is_expired(self):
        # Срок действия 24 часа
        from django.utils import timezone
        return (timezone.now() - self.created_at) > timedelta(hours=24)
