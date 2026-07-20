import logging
from datetime import timedelta
from decimal import Decimal
from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone
from core.constants import CURRENCY_CHOICES
from core.validators import validate_phone

User = get_user_model()
logger = logging.getLogger(__name__)


class PaymentProvider(models.Model):
    """
    Платёжный провайдер (эквайринг)
    Все настройки хранятся в JSON для максимальной гибкости
    """
    name = models.CharField(
        max_length=100,
        verbose_name='Название провайдера'
    )

    # Все настройки в JSON
    config = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='Настройки провайдера',
        help_text='API ключи, токены, и другие параметры'
    )

    # Настройки
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активен'
    )
    is_default = models.BooleanField(
        default=False,
        verbose_name='По умолчанию'
    )

    # Комиссия эквайринга
    commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        verbose_name='Комиссия провайдера (%)'
    )
    commission_fixed = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Фиксированная комиссия (₽)'
    )

    payment_link_ttl_minutes = models.PositiveIntegerField(
        default=30,
        verbose_name='Срок жизни ссылки на оплату (минут)',
        help_text='Неоплаченная бронь с этим провайдером автоматически отменяется, если с момента '
                   'создания платежа (или брони, если платёж ещё не создан) прошло больше указанного '
                   'времени — см. bookings.management.commands.expire_unpaid_bookings'
    )

    # Опционально: какой класс-обработчик использовать
    handler_class = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='Класс-обработчик',
        help_text='Например: payments.handlers.StripeHandler'
    )
    
    slug = models.SlugField(
        max_length=50,
        unique=True,
        blank=True,
        null=True,
        verbose_name='Идентификатор для вебхуков'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'payment_providers'
        verbose_name = 'Платёжный провайдер'
        verbose_name_plural = 'Платёжные провайдеры'
        ordering = ['-is_default', 'name']

    def __str__(self):
        return self.name

    def get_config_value(self, key, default=None):
        """Безопасное получение значения из конфига"""
        return self.config.get(key, default)


class PlatformCommission(models.Model):
    """
    Справочник комиссий платформы (архетипы)
    """
    name = models.CharField(
        max_length=100,
        unique=True,
        default='Стандартная',  # Добавляем default
        verbose_name='Название комиссии'
    )
    commission_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=5.0,
        verbose_name='Комиссия платформы (%)'
    )
    commission_fixed = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Фиксированная комиссия платформы (₽)'
    )
    description = models.TextField(
        blank=True,
        null=True,
        verbose_name='Описание'
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активна'
    )
    is_default = models.BooleanField(
        default=False,
        verbose_name='По умолчанию'
    )
    apply_to_manual_bookings = models.BooleanField(
        default=False,
        verbose_name='Применять к вручную созданным броням',
        help_text='Если включено — при создании ручной брони (без оплаты через сервис) '
                   'комиссия фиксируется отдельным платежом (Payment, payment_type=manual) '
                   'по текущей ставке — только для отчётности. Баланс не используется: '
                   'взаиморасчёт по этой комиссии ведётся вручную, по договору с владельцем'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'platform_commissions'
        verbose_name = 'Комиссия платформы'
        verbose_name_plural = 'Комиссии платформы'
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f"{self.name} ({self.commission_percent}% + {self.commission_fixed} ₽)"

    def calculate_commission(self, amount):
        """Рассчитывает комиссию для указанной суммы"""
        return amount * (self.commission_percent / 100) + self.commission_fixed


class Payment(models.Model):
    """
    Модель для хранения платежей
    """
    PAYMENT_STATUS = [
        ('created', 'Создан'),
        ('pending', 'В обработке'),
        ('paid', 'Оплачен'),
        ('failed', 'Ошибка'),
        ('canceled', 'Отменён'),
        ('refund_pending', 'Возврат инициирован'),
        ('refunded', 'Возвращён'),
    ]

    PAYMENT_TYPES = [
        ('balance', 'Пополнение баланса'),
        ('deposit', 'Предоплата за бронирование'),
        ('full', 'Полная оплата бронирования'),
        ('subscription', 'Оплата подписки'),
        ('manual', 'Ручная бронь (комиссия к учёту, без движения денег через сервис)'),
    ]

    # Связи
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='payments',
        verbose_name='Плательщик'
    )
    booking = models.ForeignKey(
        'bookings.Booking',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments',
        verbose_name='Бронирование'
    )
    tariff = models.ForeignKey(
        'accounts.Tariff',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments',
        verbose_name='Оплаченный тариф'
    )
    provider = models.ForeignKey(
        PaymentProvider,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments',
        verbose_name='Платёжный провайдер'
    )
    applied_commission = models.ForeignKey(
        PlatformCommission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='payments',
        verbose_name='Применённая комиссия'
    )

    # Основные поля
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Сумма платежа'
    )
    currency = models.CharField(
        max_length=3, choices=CURRENCY_CHOICES, default='RUB', verbose_name='Валюта',
        help_text='Для оплаты бронирования — валюта объекта размещения; для подписки/баланса — валюта платформы (RUB)'
    )
    commission = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Сумма комиссий'
    )
    amount_after_commission = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Сумма за вычетом комиссий'
    )
    price_adjustment_type = models.CharField(
        max_length=10, choices=[('percent', 'Процент'), ('fixed', 'Фиксированная сумма')],
        default='percent', verbose_name='Тип наценки/скидки',
        help_text='Только для payment_type=manual (bookings.Booking.price_adjustment_type)'
    )
    price_adjustment_value = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Наценка/скидка',
        help_text='Только для payment_type=manual — скидка/наценка, применённая к цене тарифа '
                   'при создании ручной брони (bookings.Booking.price_adjustment_value). '
                   'Положительное значение — скидка, отрицательное — наценка.'
    )
    base_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Цена до скидки',
        help_text='Только для payment_type=manual с выбранным тарифом — цена за период по '
                   'тарифу до применения наценки/скидки'
    )
    refund_penalty_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Штраф за отмену',
        help_text='Заполняется при возврате (process_refund) — считается по правилам аннуляции '
                   'тарифа брони (bookings.utils.calculate_cancellation_penalty)'
    )
    refund_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Сумма возврата гостю',
        help_text='amount - refund_penalty_amount - refund_provider_fee_amount, заполняется при возврате'
    )
    refund_provider_fee_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name='Комиссия эквайринга при возврате',
        help_text='Невозвратная комиссия провайдера (PaymentProvider.commission_percent/commission_fixed) '
                   'от суммы платежа — удерживается отдельно от штрафа за отмену, заполняется при возврате'
    )
    payment_type = models.CharField(
        max_length=20,
        choices=PAYMENT_TYPES,
        verbose_name='Тип платежа'
    )
    status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS,
        default='created',
        verbose_name='Статус платежа'
    )

    # Внешние данные
    external_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='ID в платёжной системе'
    )
    external_status = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name='Статус в платёжной системе'
    )
    payment_url = models.URLField(
        blank=True,
        null=True,
        verbose_name='Ссылка на оплату'
    )
    payment_token = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='Токен платежа'
    )

    # Данные пользователя
    customer_email = models.EmailField(verbose_name='Email плательщика')
    customer_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='Имя плательщика'
    )
    customer_phone = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        validators=[validate_phone],
        verbose_name='Телефон плательщика'
    )

    # Метаданные
    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='Дополнительные данные'
    )

    # Даты
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Дата оплаты'
    )

    class Meta:
        db_table = 'payments'
        verbose_name = 'Платёж'
        verbose_name_plural = 'Платежи'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['external_id']),
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['user', 'status']),
            models.Index(fields=['provider']),
        ]

    def __str__(self):
        return f"Платёж #{self.id} - {self.amount} ₽ ({self.status})"

    def calculate_commission(self):
        """
        Рассчитывает комиссии для платежа
        """
        if self.payment_type in ('subscription', 'balance'):
            # Оплата тарифа или пополнение баланса — владелец отеля платит
            # напрямую платформе за её услуги, а не гость за бронь, с
            # которой платформа берёт свой процент. Комиссии
            # (эквайринга/платформы) здесь неприменимы в обоих случаях.
            self.commission = Decimal('0')
            self.amount_after_commission = self.amount
            return self.amount_after_commission

        # 1. Комиссия эквайринга
        provider_commission = 0
        if self.provider:
            provider_commission = (
                    self.amount * (self.provider.commission_percent / 100) +
                    self.provider.commission_fixed
            )

        # 2. Комиссия платформы (индивидуальная для пользователя)
        platform_commission = 0
        if self.user.platform_commission_id and self.user.platform_commission.is_active:
            platform_commission = self.user.platform_commission.calculate_commission(self.amount)
            self.applied_commission = self.user.platform_commission

        # 3. Итоговая комиссия
        self.commission = provider_commission + platform_commission
        self.amount_after_commission = self.amount - self.commission

        return self.amount_after_commission

    def mark_as_paid(self):
        """Отмечает платёж как оплаченный"""
        self.status = 'paid'
        self.paid_at = timezone.now()
        self.save()

        if self.payment_type == 'balance':
            self._add_balance_to_user()
        elif self.payment_type in ['deposit', 'full']:
            self._process_booking_payment()
        elif self.payment_type == 'subscription':
            if self.provider_id and self.provider.slug == 'balance':
                self._deduct_from_balance()
            self._activate_subscription()

        self._notify_payment_received()

    def _notify_payment_received(self):
        """
        In-app уведомление — параллельно основной обработке выше, не влияет
        на неё (см. notifications/services.py). Гостевая оплата (deposit/full)
        уходит владельцу юнита + его менеджерам (notify_unit_stakeholders);
        оплата подписки/баланса — только владельцу аккаунта (notify_owner),
        менеджерам эта категория не назначается (accounts.User.NOTIFICATION_CATEGORIES).
        """
        from notifications.services import notify_owner, notify_unit_stakeholders

        if self.payment_type in ('deposit', 'full') and self.booking_id:
            notify_unit_stakeholders(
                self.booking.unit, 'payment', 'payment_received',
                f'Получена оплата за бронь «{self.booking.unit.name}»',
                f'Сумма: {self.amount} {self.currency}',
                data={'payment_id': self.id, 'booking_id': self.booking_id},
            )
        elif self.payment_type in ('subscription', 'balance'):
            title = (
                'Оплата подписки прошла' if self.payment_type == 'subscription' else 'Баланс пополнен'
            )
            notify_owner(
                self.user, 'subscription', 'subscription_payment_received',
                title, f'Сумма: {self.amount} {self.currency}',
                data={'payment_id': self.id},
            )

    def process_refund(self, penalty_amount=None):
        """
        Возвращает деньги гостю через провайдера, у которого была принята
        оплата. Деньги гостя не проходят через баланс платформы (симметрично
        тому, что mark_as_paid() их туда для deposit/full и не заводил),
        поэтому Transaction здесь не создаётся.

        penalty_amount — штраф за отмену. Если не передан явно, считается по
        правилам аннуляции тарифа брони (bookings.utils.calculate_cancellation_penalty)
        на текущий момент — это старое поведение, для ручного возврата одного
        платежа (POST /payments/{id}/refund/). Явно передаётся при оркестрации
        возврата по всей брони сразу несколькими платежами
        (bookings.services._refund_platform_payments) — там штраф на бронь
        считается один раз и распределяется по платежам, а не пересчитывается
        заново на каждый (иначе задвоился бы при 2+ платежах через сервис).

        Комиссия эквайринга (PaymentProvider.commission_percent/commission_fixed —
        та же, что уже списывается при оплате через Payment.calculate_commission())
        не возвращается провайдером — удерживается из суммы возврата отдельно
        от штрафа и сохраняется в refund_provider_fee_amount для отчётности.

        Статус сразу после инициации — refund_pending (сохраняется в БД до
        обращения к провайдеру, а не только в памяти — реальный провайдер
        может отвечать не мгновенно). Переход в refunded происходит, только
        если handler.refund_payment() вернул success=True; иначе платёж
        остаётся в refund_pending — для реального провайдера это значит
        "возврат запрошен, ждём подтверждения" (пока обрабатывается только
        синхронно, без вебхука — TestPaymentHandler всегда успешен, поэтому
        промежуточное состояние в тестовом режиме практически не наблюдаемо).

        Повторный вызов на платеже, уже находящемся в refund_pending (сеть
        подвела в прошлый раз, провайдер явно отказал и т.п.), — штатный
        способ повторить попытку: суммы возврата НЕ пересчитываются заново
        (используются уже сохранённые refund_penalty_amount/
        refund_provider_fee_amount/refund_amount), penalty_amount на этот
        вызов игнорируется — иначе при штрафе, зависящем от текущего
        момента (calculate_cancellation_penalty), повтор мог бы посчитать
        другую сумму, чем была согласована и показана владельцу в превью.

        Сетевой сбой/исключение при обращении к обработчику не пробрасывается
        наружу — платёж остаётся в refund_pending, вызывающий код (например
        cancel_booking() внутри запроса на отмену брони) не падает; ошибка
        только логируется. Повторный вызов process_refund() на этом же
        платеже (см. PaymentViewSet.refund) — штатный retry.
        """
        from decimal import Decimal
        from .handlers import get_handler

        if self.status != 'refund_pending':
            if penalty_amount is None:
                penalty_amount = Decimal('0')
                if self.booking_id:
                    from bookings.utils import calculate_cancellation_penalty
                    penalty_amount = min(calculate_cancellation_penalty(self.booking), self.amount)

            provider_fee_amount = Decimal('0')
            if self.provider_id:
                provider_fee_amount = (
                    self.amount * (self.provider.commission_percent / 100) + self.provider.commission_fixed
                )
            # Штраф + комиссия эквайринга вместе не могут превышать сумму платежа.
            provider_fee_amount = min(provider_fee_amount, max(self.amount - penalty_amount, Decimal('0')))

            self.refund_penalty_amount = penalty_amount
            self.refund_provider_fee_amount = provider_fee_amount
            self.refund_amount = max(self.amount - penalty_amount - provider_fee_amount, Decimal('0'))
            self.status = 'refund_pending'
            self.save()

        try:
            result = get_handler(self.provider).refund_payment(self) or {}
        except Exception:
            logger.exception(
                'Не удалось выполнить возврат платежа #%s через провайдера — платёж остаётся в refund_pending',
                self.id,
            )
            return

        if result.get('success'):
            self.status = 'refunded'
            self.save()

    def _activate_subscription(self):
        """Продлевает подписку пользователя на срок оплаченного тарифа"""
        if not self.tariff:
            return
        user = self.user
        now = timezone.now()
        base = user.subscription_expires_at if (
            user.subscription_expires_at and user.subscription_expires_at > now
        ) else now
        user.subscription_expires_at = base + timedelta(days=self.tariff.duration_days)
        user.tariff = self.tariff
        # update_fields обязателен: self.user — закэшированный объект, который
        # мог отстать от БД (например _deduct_from_balance() уже списал баланс
        # через отдельный Transaction) — save() без update_fields перезаписал
        # бы и это устаревшим значением.
        user.save(update_fields=['subscription_expires_at', 'tariff'])

    def _add_balance_to_user(self):
        """
        Пополнение баланса пользователя. Сам баланс меняет Transaction.save() —
        здесь его трогать нельзя, иначе получится двойное начисление.
        """
        from accounts.models import Transaction

        Transaction.objects.create(
            user=self.user,
            amount=self.amount_after_commission,
            transaction_type='deposit',
            description=f'Пополнение баланса через {self.provider} (платёж #{self.id})'
        )

    def _deduct_from_balance(self):
        """
        Списывает полную стоимость тарифа с баланса (оплата через провайдера
        «Баланс», см. payments.services.create_subscription_payment). Именно
        self.amount, а не amount_after_commission — комиссия эквайринга здесь
        не при чём, с баланса просто списывается цена тарифа целиком.
        """
        from accounts.models import Transaction

        Transaction.objects.create(
            user=self.user,
            amount=self.amount,
            transaction_type='subscription',
            description=f'Оплата тарифа "{self.tariff.name if self.tariff else "-"}" с баланса (платёж #{self.id})'
        )

    def _process_booking_payment(self):
        """
        Обработка оплаты бронирования — успешный платёж через сервис (полная
        оплата ИЛИ депозит) подтверждает бронь. Депозит — это гарантия по
        тарифу (RatePlan.guarantee_type=prepayment), её оплата и есть момент
        подтверждения; остаток до заселения виден отдельно через
        booking.get_amount_due(), без отдельного статуса.
        """
        if self.booking and self.payment_type in ('full', 'deposit'):
            self.booking.status = 'confirmed'
            self.booking.save()