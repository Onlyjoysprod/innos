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
        help_text='Например: payments.handlers.TestPaymentHandler (обязателен — без него платежи через этого провайдера принимать нельзя, см. get_handler)'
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
    Справочник комиссий платформы (архетипы) — определяет размер сервисного
    сбора, который платит гость при бронировании через наши платёжные
    интерфейсы (виджет и т.п.), см. payments.services.get_booking_service_fee_amount.
    Стоимость самого проживания платформу не касается вовсе — это всегда
    расчёт между гостем и владельцем напрямую, платформа никогда не выступает
    получателем/посредником по этим деньгам и не ведёт по ним отдельного
    расчёта с владельцем.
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
    charge_service_fee_debt_for_manual_bookings = models.BooleanField(
        default=False, verbose_name='Начислять долг по сервисному сбору за ручные брони',
        help_text='Владельцы с этой комиссией — при ЗАВЕРШЕНИИ вручную созданной брони '
                   '(Booking.is_manual=True, переход status→completed) начисляется ServiceFeeDebt на '
                   'сумму сервисного сбора от финальной total_price (та же формула, что и для '
                   'гостевых броней через виджет), вместо того чтобы сбор вообще не взимался. '
                   'См. payments.services.accrue_manual_booking_service_fee_debt.'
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
        ('service_fee', 'Сервисный сбор платформы за бронирование'),
        ('subscription', 'Оплата подписки'),
        ('manual', 'Оплата проживания напрямую владельцу (мимо сервиса)'),
        ('debt_settlement', 'Погашение долга (тарифного и/или по сервисному сбору)'),
        ('addon_activation', 'Включение доп. услуги тарифа сразу (без долга)'),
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
    refunded_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0'), verbose_name='Возвращено гостю напрямую',
        help_text='Для payment_type=manual — сколько из amount владелец лично вернул гостю (обычно при '
                   'отмене брони, по правилам аннуляции тарифа, на своё усмотрение, либо возврат целиком '
                   'через POST /payments/{id}/refund/, если платёж завели по ошибке). Чисто бухгалтерская '
                   'пометка — платформа никакие деньги не переводит и не проверяет, реально ли владелец '
                   'это сделал, см. bookings.services.record_manual_refund. Для payment_type=service_fee '
                   'заполняется тем же process_refund(), но там это часть реального возврата через эквайринг.'
    )
    refunded_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Дата последнего возврата',
        help_text='Когда в последний раз менялось refunded_amount (record_manual_refund/process_refund) — '
                   'для построения истории возвратов по датам без второй записи-платежа на ту же сумму.'
    )
    refund_requested_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Запрошен возврат (сервисный сбор)',
        help_text='Владелец запросил возврат сервисного сбора через POST /payments/{id}/request_refund/ '
                   '(доступно только для уже отменённой брони, см. PaymentViewSet.request_refund) — сама '
                   'заявка ничего не возвращает, только письмо в поддержку на ручную обработку. Реальный '
                   'возврат сервисного сбора владельцу недоступен вообще (см. PaymentViewSet.refund) — '
                   'только суперпользователю/поддержке. Идемпотентно: повторный запрос письмо не дублирует.'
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
        Комиссия эквайринга (PaymentProvider.commission_percent/commission_fixed)
        временно не фиксируется ни на одном платеже (бизнес-решение) — всегда 0,
        `amount_after_commission` равен полной сумме. Прежняя формула для
        service_fee (единственного типа, где она реально была не нулевой)
        оставлена закомментированной ниже для быстрого включения обратно.
        Комиссии платформы отдельно не считаем ни с одного платежа: для
        service_fee вся сумма и так целиком собственный сбор платформы — она
        уже посчитана через PlatformCommission.calculate_commission(total_price)
        при создании платежа (см. payments.services.get_booking_service_fee_amount),
        считать её ещё раз здесь было бы задвоением. Стоимость проживания
        (payment_type=manual) платформа не касается вовсе, поэтому и с неё
        никакой комиссии не берёт.
        """
        # provider_commission = Decimal('0')
        # if self.payment_type not in ('subscription', 'balance', 'manual') and self.provider:
        #     provider_commission = (
        #             self.amount * (self.provider.commission_percent / 100) +
        #             self.provider.commission_fixed
        #     )
        self.commission = Decimal('0')
        self.amount_after_commission = self.amount

        return self.amount_after_commission

    def mark_as_paid(self):
        """Отмечает платёж как оплаченный"""
        self.status = 'paid'
        self.paid_at = timezone.now()
        self.save()

        if self.payment_type == 'balance':
            self._add_balance_to_user()
        elif self.payment_type == 'service_fee':
            self._process_booking_service_fee()
        elif self.payment_type == 'subscription':
            if self.provider_id and self.provider.slug == 'balance':
                self._deduct_from_balance()
            elif self.provider_id and self.provider.slug == 'tariff_debt':
                self._accrue_tariff_debt()
            self._activate_subscription()
        elif self.payment_type == 'debt_settlement':
            self._apply_debt_settlement()
        elif self.payment_type == 'addon_activation':
            self._activate_addon()

        self._notify_payment_received()

    def _notify_payment_received(self):
        """
        In-app уведомление — параллельно основной обработке выше, не влияет
        на неё (см. notifications/services.py). Оплата сервисного сбора
        уходит владельцу юнита + его менеджерам (notify_unit_stakeholders);
        оплата подписки/баланса — только владельцу аккаунта (notify_owner),
        менеджерам эта категория не назначается (accounts.User.NOTIFICATION_CATEGORIES).
        """
        from notifications.services import notify_owner, notify_unit_stakeholders

        if self.payment_type == 'service_fee' and self.booking_id:
            notify_unit_stakeholders(
                self.booking.unit, 'payment', 'payment_received',
                f'Оплачен сервисный сбор за бронь «{self.booking.unit.name}»',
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

    def process_refund(self, amount=None):
        """
        Возвращает деньги гостю. Для payment_type=manual (оплата проживания
        напрямую владельцу, мимо платформы — например, если платёж завели по
        ошибке) — никакого эквайринга нет, поэтому просто синхронно
        помечаем как возвращённый, без похода к провайдеру.

        amount не обязателен — по умолчанию весь ещё не возвращённый остаток
        (amount - refunded_amount). Можно передать любую сумму до остатка
        включительно — частичный возврат (тот же паттерн, что и
        bookings.services.record_manual_refund, только для одного платежа, а
        не распределённый по всем manual-платежам брони). Статус переключается
        в 'refunded', только когда refunded_amount в итоге покрыл amount
        целиком — до этого остаётся 'paid', повторный вызов донабирает
        остаток. `Booking.get_paid_amount()`/`get_manual_paid_amount()` после
        этого сами пересчитаются корректно — они вычитают refunded_amount.

        Для payment_type=service_fee — amount игнорируется, возврат всегда
        на полную сумму через провайдера, у которого была принята оплата
        (единственный вид платежа, который вообще проходит через наш
        эквайринг) — частичный возврат провайдеру не поддерживаем
        (осознанное решение). Деньги гостя не проходят через баланс
        платформы, поэтому Transaction здесь не создаётся.

        Штраф за отмену брони (bookings.utils.calculate_cancellation_penalty) —
        это про деньги владельца за проживание, к сервисному сбору отношения
        не имеет (см. bookings.services.get_cancellation_preview) и здесь не
        учитывается. Комиссия эквайринга (PaymentProvider.commission_percent/
        commission_fixed) тоже временно не учитывается — бизнес-решение,
        формула оставлена ниже закомментированной для быстрого включения
        обратно, если понадобится.

        Статус сразу после инициации (service_fee) — refund_pending
        (сохраняется в БД до обращения к провайдеру, а не только в памяти —
        реальный провайдер может отвечать не мгновенно). Переход в refunded
        происходит, только если handler.refund_payment() вернул success=True;
        иначе платёж остаётся в refund_pending — для реального провайдера это
        значит "возврат запрошен, ждём подтверждения" (пока обрабатывается
        только синхронно, без вебхука — TestPaymentHandler всегда успешен,
        поэтому промежуточное состояние в тестовом режиме практически не
        наблюдаемо).

        Повторный вызов на платеже, уже находящемся в refund_pending (сеть
        подвела в прошлый раз, провайдер явно отказал и т.п.), — штатный
        способ повторить попытку: суммы возврата НЕ пересчитываются заново
        (используются уже сохранённые refund_provider_fee_amount/refund_amount).

        Сетевой сбой/исключение при обращении к обработчику не пробрасывается
        наружу — платёж остаётся в refund_pending, вызывающий код (например
        cancel_booking() внутри запроса на отмену брони) не падает; ошибка
        только логируется. Повторный вызов process_refund() на этом же
        платеже (см. PaymentViewSet.refund) — штатный retry.
        """
        from decimal import Decimal
        from django.utils.translation import gettext_lazy as _
        from rest_framework.exceptions import ValidationError
        from .handlers import get_handler

        if self.payment_type == 'manual':
            remaining = self.amount - self.refunded_amount
            if amount is None:
                amount = remaining
            elif amount > remaining:
                raise ValidationError({
                    'detail': _('Сумма превышает остаток к возврату по этому платежу (%(amount)s)')
                    % {'amount': remaining}
                })
            self.refunded_amount += amount
            self.refunded_at = timezone.now()
            self.refund_penalty_amount = Decimal('0')
            self.refund_provider_fee_amount = Decimal('0')
            self.refund_amount = self.refunded_amount
            if self.refunded_amount >= self.amount:
                self.status = 'refunded'
            self.save()
            return

        if self.status != 'refund_pending':
            # Комиссия эквайринга временно не учитывается при возврате (бизнес-решение).
            # Прежняя формула — раскомментировать, чтобы вернуть удержание:
            # provider_fee_amount = Decimal('0')
            # if self.provider_id:
            #     provider_fee_amount = (
            #         self.amount * (self.provider.commission_percent / 100) + self.provider.commission_fixed
            #     )
            provider_fee_amount = Decimal('0')

            self.refund_penalty_amount = Decimal('0')
            self.refund_provider_fee_amount = provider_fee_amount
            self.refund_amount = max(self.amount - provider_fee_amount, Decimal('0'))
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
            self.refunded_amount = self.amount
            self.refunded_at = timezone.now()
            self.status = 'refunded'
            self.save()

    def _activate_subscription(self):
        """
        Активирует оплаченный тариф пользователю — продлевает остаток срока,
        только если новый тариф из ТОГО ЖЕ плана (TariffPlan), что и текущий
        (например Базовый 1 месяц -> Базовый 6 месяцев — просто докупает
        подольше на то же лимиты). Если план другой (апгрейд/даунгрейд на
        принципиально другой набор лимитов, например Базовый -> Бизнес) —
        остаток старого срока СГОРАЕТ, новый срок считается от текущего
        момента: иначе получалась бы дыра — оплата дорогого тарифа "задним
        числом" наследовала бы неиспользованные дни дешёвого, business ничего
        с этого не выигрывает и не проигрывает, просто это другой продукт.
        Фронт обязан предупреждать пользователя об этом ДО оплаты (сравнивая
        plan.id нового тарифа и tariff.plan.id текущего).
        """
        if not self.tariff:
            return
        user = self.user
        now = timezone.now()
        currently_active = user.subscription_expires_at and user.subscription_expires_at > now
        same_plan = currently_active and user.tariff_id and user.tariff.plan_id == self.tariff.plan_id
        base = user.subscription_expires_at if same_plan else now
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

    def _accrue_tariff_debt(self):
        """
        Тариф/автопродление "в долг" (провайдер `tariff_debt`, см.
        payments.services.create_subscription_payment) — баланс не трогает.
        Если часть суммы всё же списана с баланса (гибрид при автопродлении
        — баланса хватило частично, см. payments.services), она уже
        передана сюда через metadata['from_balance'] и списывается отдельно
        withdrawal-транзакцией; в долг уходит только остаток.
        """
        from accounts.models import Transaction
        from .models import TariffDebt

        from_balance = Decimal(str(self.metadata.get('from_balance') or '0'))
        if from_balance > 0:
            Transaction.objects.create(
                user=self.user,
                amount=from_balance,
                transaction_type='withdrawal',
                description=f'Частичная оплата тарифа с баланса, остаток — в долг (платёж #{self.id})'
            )

        debt_amount = self.amount - from_balance
        if debt_amount > 0:
            TariffDebt.objects.create(
                owner=self.user, tariff=self.tariff, payment=self, amount=debt_amount,
                month=timezone.now().date().replace(day=1),
            )

    def _apply_debt_settlement(self):
        """
        Погашение долга (тарифного и/или сервисного, единым платежом) —
        см. payments.services.apply_debt_settlement/create_debt_settlement_payment.
        `from_balance` в metadata — сколько из суммы платежа реально ушло с
        баланса владельца (гибрид: баланс + реальный провайдер на остаток),
        списывается здесь отдельной withdrawal-транзакцией; финализация
        погашения (привязка позиций долга к DebtSettlement, бонус) — в
        apply_debt_settlement(), общей и для оплаты, и для суперпользователя.
        """
        from decimal import Decimal as _Decimal
        from accounts.models import Transaction
        from .services import apply_debt_settlement

        from_balance = _Decimal(str(self.metadata.get('from_balance') or '0'))
        if from_balance > 0:
            Transaction.objects.create(
                user=self.user,
                amount=from_balance,
                transaction_type='withdrawal',
                description=f'Погашение долга с баланса (платёж #{self.id})'
            )

        # Позиции долга зафиксированы (как id) уже в момент создания платежа
        # (create_debt_settlement_payment) — не по месяцу заново, чтобы не
        # подхватить долг, начисленный уже ПОСЛЕ создания платежа, но до
        # прихода вебхука/подтверждения.
        apply_debt_settlement(
            self.user,
            tariff_debt_ids=self.metadata.get('tariff_debt_ids') or [],
            service_fee_debt_ids=self.metadata.get('service_fee_debt_ids') or [],
            settled_via='payment',
            payment=self,
            from_balance_amount=from_balance,
        )

    def _activate_addon(self):
        """
        Активирует доп. услугу тарифа после успешной оплаты СРАЗУ (без
        долга) — см. payments.services.create_addon_activation_payment.
        Списание с баланса — здесь же (если оплачено provider=balance),
        аналог _deduct_from_balance, но withdrawal и без привязки к тарифу.
        """
        from accounts.models import TariffAddon, UserTariffAddon, Transaction

        if self.provider_id and self.provider.slug == 'balance':
            Transaction.objects.create(
                user=self.user, amount=self.amount, transaction_type='withdrawal',
                description=f'Включение доп. услуги тарифа с баланса (платёж #{self.id})',
            )

        addon = TariffAddon.objects.filter(pk=self.metadata.get('addon_id')).first()
        if not addon:
            return
        # Идемпотентность (повторный вызов, например ретрай вебхука) — не
        # создавать второй активный эпизод для той же услуги.
        if UserTariffAddon.objects.filter(owner=self.user, addon=addon, deactivated_at__isnull=True).exists():
            return
        UserTariffAddon.objects.create(owner=self.user, addon=addon)

    def _process_booking_service_fee(self):
        """
        Обработка оплаты сервисного сбора — успешный платёж снимает бронь с
        awaiting_payment, но НЕ переводит её сразу в confirmed: сбор — это
        только плата за использование сервиса бронирования, а не за
        проживание (той денег через платформу вообще не проходит, см.
        payments.services.get_booking_service_fee_amount), поэтому подтвердить
        бронь по-прежнему должен владелец — так же, как ручную бронь или
        бронь с guarantee_type=none.

        total_price брони НЕ уменьшаем — это полная (рэковая) цена, сервисный
        сбор входит в неё как часть, а не вычитается из неё. Сколько из
        total_price уже покрыто — целиком забота Booking.get_paid_amount(),
        которая учитывает и оплаченный сервисный сбор, и manual-платежи
        владельцу напрямую. Применяется один раз — гейт по awaiting_payment
        защищает от повторного перевода статуса при повторном вебхуке/ретрае.
        """
        if self.booking and self.booking.status == 'awaiting_payment':
            self.booking.status = 'pending'
            self.booking.save()


class DebtSettlement(models.Model):
    """
    Одно погашение долга — покрывает тарифный и/или сервисный долг сразу
    (единый механизм, см. payments.services.apply_debt_settlement). Не
    хранит сам список погашенных позиций — они находятся обратной связью
    через TariffDebt.settlement/ServiceFeeDebt.settlement.
    """
    SETTLED_VIA_CHOICES = [
        ('payment', 'Оплата'),
        ('superuser_paid', 'Отмечено оплаченным суперпользователем'),
        ('superuser_writeoff', 'Списано суперпользователем без оплаты'),
    ]

    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='debt_settlements')
    tariff_debt_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                              verbose_name='Покрыто тарифного долга')
    service_fee_debt_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                                    verbose_name='Покрыто сервисного долга')
    bonus_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                        verbose_name='Бонус-скидка (только сервисная часть)')
    from_balance_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                               verbose_name='Из них с баланса')
    settled_via = models.CharField(max_length=20, choices=SETTLED_VIA_CHOICES, verbose_name='Способ погашения')
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='debt_settlement')
    settled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+', verbose_name='Суперпользователь (для settled_via != payment)')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'debt_settlements'
        verbose_name = 'Погашение долга'
        verbose_name_plural = 'Погашения долга'
        ordering = ['-created_at']

    def __str__(self):
        total = self.tariff_debt_amount + self.service_fee_debt_amount
        return f"{self.owner.username} — {total} ({self.get_settled_via_display()})"

    @property
    def total_amount(self):
        return self.tariff_debt_amount + self.service_fee_debt_amount


class TariffDebt(models.Model):
    """
    Долг за тариф платформы — покупка/автопродление тарифа, не покрытое
    (полностью или частично) балансом на момент операции, либо доп. услуга
    тарифа, включённая на уже действующем тарифе (см. accounts.models.
    UserTariffAddon, payments.services.activate_tariff_addon). Баланс сам
    по себе никогда не уходит в минус — весь непокрытый остаток живёт
    здесь. См. payments.services.get_total_outstanding_debt/
    apply_debt_settlement.
    """
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tariff_debts')
    tariff = models.ForeignKey('accounts.Tariff', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='debts')
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='caused_tariff_debts',
                                 help_text='Платёж за подписку, породивший этот долг (пусто — долг за '
                                           'доп. услугу, включённую отдельно, см. addon)')
    addon = models.ForeignKey('accounts.TariffAddon', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='caused_debts',
                               help_text='Заполнено, если долг начислен включением доп. услуги на уже '
                                         'действующем тарифе (не покупкой/продлением самого тарифа)')
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Сумма')
    month = models.DateField(verbose_name='Месяц начисления (1-е число)')
    accrued_at = models.DateTimeField(auto_now_add=True)
    settlement = models.ForeignKey(DebtSettlement, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='tariff_debts')

    class Meta:
        db_table = 'tariff_debts'
        verbose_name = 'Долг за тариф'
        verbose_name_plural = 'Долги за тариф'
        ordering = ['-accrued_at']

    def __str__(self):
        return f"{self.reference} — {self.owner.username}: {self.amount}"

    @property
    def reference(self):
        return f'TD-{self.id:06d}'


class ServiceFeeDebt(models.Model):
    """
    Долг по сервисному сбору с брони, созданной вручную (Booking.is_manual)
    — платформа обычно получает сервисный сбор только от гостя через
    виджет; здесь тот же сбор начисляется владельцу в долг, если у его
    PlatformCommission включён charge_service_fee_debt_for_manual_bookings.
    Начисляется ровно один раз — в момент завершения брони (status→completed),
    от финальной total_price на тот момент, см.
    payments.services.accrue_manual_booking_service_fee_debt.

    is_reversed/reversed_at — исторические поля от прежней схемы (долг
    начислялся при создании брони и сторнировался при отмене). Начиная с
    перехода на начисление по завершении отменить уже completed-бронь
    нельзя (см. bookings.services.cancel_booking), так что новый код эти
    поля больше не выставляет — оставлены только для уже существующих
    строк, начисленных до перехода.
    """
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='service_fee_debts')
    booking = models.ForeignKey('bookings.Booking', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='service_fee_debts')
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Сумма')
    month = models.DateField(verbose_name='Месяц начисления (1-е число)')
    accrued_at = models.DateTimeField(auto_now_add=True)
    is_reversed = models.BooleanField(default=False, verbose_name='Сторнирован')
    reversed_at = models.DateTimeField(null=True, blank=True)
    settlement = models.ForeignKey(DebtSettlement, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='service_fee_debts')

    class Meta:
        db_table = 'service_fee_debts'
        verbose_name = 'Долг по сервисному сбору'
        verbose_name_plural = 'Долги по сервисному сбору'
        ordering = ['-accrued_at']

    def __str__(self):
        return f"{self.reference} — {self.owner.username}: {self.amount}"

    @property
    def reference(self):
        return f'SF-{self.id:06d}'


class ServiceFeeDebtMonthlyBonus(models.Model):
    """
    Гарантирует, что бонус-скидка (см. TariffPlan.monthly_service_fee_bonus_threshold)
    выдаётся не больше одного раза за календарный месяц одному владельцу,
    даже если долг за этот месяц гасится несколькими отдельными платежами.
    """
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='service_fee_debt_bonuses')
    month = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    settlement = models.ForeignKey(DebtSettlement, on_delete=models.CASCADE, related_name='monthly_bonuses')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'service_fee_debt_monthly_bonuses'
        verbose_name = 'Бонус за месяц (сервисный сбор)'
        verbose_name_plural = 'Бонусы за месяц (сервисный сбор)'
        unique_together = ('owner', 'month')

    def __str__(self):
        return f"{self.owner.username} — {self.month}: {self.amount}"