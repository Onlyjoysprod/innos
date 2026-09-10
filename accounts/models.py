import uuid
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db import transaction as db_transaction
from django.contrib.auth.models import AbstractUser
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from datetime import timedelta
from core.constants import CURRENCY_CHOICES, LANGUAGE_CHOICES
from core.tz import validate_timezone_name
from core.utils import absolute_media_url
from core.validators import validate_phone

inn_validator = RegexValidator(
    regex=r'^\d{10}(\d{2})?$',
    message=_('ИНН должен содержать 10 цифр (юр. лицо) или 12 цифр (ИП)')
)

# Категории in-app уведомлений (notifications.Notification.category), которые
# можно назначить менеджеру. 'subscription' сюда не входит — это биллинг
# аккаунта владельца, менеджеру не назначается вовсе. Вынесено на уровень
# модуля (а не только атрибут класса), т.к. Django-миграциям нужен
# импортируемый callable для default JSONField.
MANAGER_NOTIFICATION_CATEGORIES = ['booking', 'payment']


def _default_manager_notification_categories():
    return list(MANAGER_NOTIFICATION_CATEGORIES)


class TariffPlan(models.Model):
    """
    Продуктовый план тарифа (например "Пробный"/"Базовый"/"Бизнес") — общие
    для всех сроков подписки ограничения и признак пробного плана. Одна
    строка на план, НЕ на конкретный купленный срок — те живут в Tariff
    (price/duration_days/is_active/is_for_all), которая ссылается сюда через
    Tariff.plan. До этой модели max_*/is_trial дублировались в каждой строке
    Tariff одного плана (по одной на "Базовый 1/6/12 месяцев") — правка
    лимита требовала синхронно менять несколько строк вручную и создавала
    риск рассинхрона; теперь источник истины один на план.
    """
    name = models.CharField(max_length=100, verbose_name='Название плана')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')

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
    max_sales_channels = models.PositiveIntegerField(
        default=0,
        verbose_name='Максимум подключений каналов продаж',
        help_text='Сколько подключений к каналам продаж (sales_channels.ChannelConnection) может '
                   'завести владелец на этом тарифе — 0 означает, что каналы продаж на тарифе '
                   'недоступны вовсе. См. sales_channels.views.ChannelConnectionViewSet.perform_create.'
    )
    max_widgets = models.PositiveIntegerField(
        default=1,
        verbose_name='Максимум виджетов',
        help_text='Сколько встраиваемых виджетов (widget.Widget) может завести владелец на этом '
                   'тарифе — 0 означает, что виджеты на тарифе недоступны вовсе. См. '
                   'widget.views.WidgetViewSet.perform_create.'
    )
    max_email_templates = models.PositiveIntegerField(
        default=1,
        verbose_name='Максимум email-шаблонов',
        help_text='Сколько email-шаблонов (email_templates.EmailTemplate) может завести владелец на '
                   'этом тарифе. См. email_templates.views.EmailTemplateViewSet.perform_create.'
    )
    max_rate_plans = models.PositiveIntegerField(
        default=10,
        verbose_name='Максимум тарифных планов',
        help_text='Сколько тарифных планов (rateplans.RatePlan) может завести владелец на этом '
                   'тарифе — 0 означает, что создание тарифных планов недоступно вовсе. См. '
                   'rateplans.views.RatePlanViewSet.perform_create.'
    )

    is_trial = models.BooleanField(default=False, verbose_name='Пробный план')
    is_recommended = models.BooleanField(
        default=False, verbose_name='Рекомендуемый план',
        help_text='Чисто для фронта — пометить план бейджем "рекомендуем". Ни на что в бэкенде не '
                   'влияет. Как и is_trial, одновременно может быть выставлен только у одного плана.'
    )

    negative_balance_limit = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('-20000'),
        verbose_name='Лимит долга (блокировка)',
        help_text='Отрицательное число. Как только сумма непогашенного долга владельца '
                   '(TariffDebt + ServiceFeeDebt, см. payments.services.get_total_outstanding_debt) '
                   'достигает |этого значения| — аккаунт блокируется так же, как при истёкшей подписке '
                   '(см. core.permissions.HasActiveSubscription, accounts.models.User.is_debt_blocked).'
    )
    monthly_service_fee_bonus_threshold = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name='Порог сервисного сбора для бонуса',
        help_text='Если за календарный месяц совокупная сумма сервисного сбора владельца (оплаченного '
                   'гостями + начисленного в долг по ручным броням — см. '
                   'payments.services.get_monthly_service_fee_total) достигает этого значения, при '
                   'погашении долга за этот месяц предоставляется разовая скидка = базовой стоимости '
                   'тарифа (Tariff.price, без доп. услуг). Пусто — бонус для этого плана отключён.'
    )
    addons = models.ManyToManyField(
        'TariffAddon', blank=True, related_name='plans', verbose_name='Доступные доп. услуги',
        help_text='Какие доп. услуги (TariffAddon) вообще доступны владельцам на этом плане — '
                   'общий принцип с max_hotels и т.п., один раз на план. Цена каждой услуги для '
                   'конкретного срока подписки — в TariffAddonPrice(tariff, addon, price).'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tariff_plans'
        verbose_name = 'План тарифа'
        verbose_name_plural = 'Планы тарифов'

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """
        Пробный план и рекомендуемый план — каждый всегда ровно один
        (независимо друг от друга — план теоретически может быть и тем, и
        другим сразу). При сохранении плана с is_trial=True все ОСТАЛЬНЫЕ
        планы теряют этот флаг, а заодно все Tariff-варианты бывшего
        пробного плана теряют is_for_all (чтобы не всплыли в публичном
        списке как обычный платный вариант без явного решения
        администратора). is_recommended — чисто фронтовая пометка "показать
        бейджем", без побочных эффектов на Tariff.
        """
        with db_transaction.atomic():
            if self.is_trial:
                other_trial_plan_ids = list(
                    TariffPlan.objects.filter(is_trial=True).exclude(pk=self.pk).values_list('pk', flat=True)
                )
                if other_trial_plan_ids:
                    TariffPlan.objects.filter(pk__in=other_trial_plan_ids).update(is_trial=False)
                    Tariff.objects.filter(plan_id__in=other_trial_plan_ids).update(is_for_all=False)
            if self.is_recommended:
                TariffPlan.objects.filter(is_recommended=True).exclude(pk=self.pk).update(is_recommended=False)
            super().save(*args, **kwargs)


class Tariff(models.Model):
    """
    Купленный/выбираемый вариант тарифа — конкретный срок подписки (price,
    duration_days) конкретного TariffPlan. Ограничения (max_hotels и т.п.) и
    признак пробного тарифа общие для всех вариантов одного плана — читаются
    через свойства ниже, делегирующие в self.plan, чтобы не переписывать
    десяток мест по кодовой базе (perform_create-лимиты в hotels/units/
    services/sales_channels/widget, payments.services.get_tariff_limit_violations
    и т.д.), которые как читали tariff.max_hotels/tariff.is_trial, так и
    продолжают это делать.
    """
    plan = models.ForeignKey(TariffPlan, on_delete=models.PROTECT, related_name='tariffs', verbose_name='План')
    name = models.CharField(max_length=100, verbose_name='Название тарифа')
    description = models.TextField(
        blank=True, null=True, verbose_name='Описание варианта',
        help_text='Особенность именно этого срока (например скидка за предоплату) — общее описание '
                   'плана живёт на TariffPlan.description.'
    )

    # Дополнительные возможности
    is_active = models.BooleanField(default=True, verbose_name='Активен')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Цена тарифа')
    duration_days = models.PositiveIntegerField(default=30, verbose_name='Длительность подписки (дней)')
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

    @property
    def max_hotels(self):
        return self.plan.max_hotels

    @property
    def max_units(self):
        return self.plan.max_units

    @property
    def max_services(self):
        return self.plan.max_services

    @property
    def max_managers(self):
        return self.plan.max_managers

    @property
    def max_sales_channels(self):
        return self.plan.max_sales_channels

    @property
    def max_widgets(self):
        return self.plan.max_widgets

    @property
    def max_email_templates(self):
        return self.plan.max_email_templates

    @property
    def max_rate_plans(self):
        return self.plan.max_rate_plans

    @property
    def is_trial(self):
        return self.plan.is_trial

    @property
    def negative_balance_limit(self):
        return self.plan.negative_balance_limit

    @property
    def monthly_service_fee_bonus_threshold(self):
        return self.plan.monthly_service_fee_bonus_threshold


class TariffAddon(models.Model):
    """
    Каталог доп. услуг тарифов — создаётся отдельно (в Django admin, как
    обычные Tariff), не привязан к цене напрямую. Доступность услуги на
    плане — TariffPlan.addons (M2M, общий принцип с max_hotels и т.п.).
    Цена услуги для конкретного срока подписки — TariffAddonPrice(tariff,
    addon, price): одна и та же услуга может стоить по-разному для
    "Базовый 1 месяц"/"Базовый 6 месяцев".
    """
    name = models.CharField(max_length=100, verbose_name='Название')
    description = models.TextField(blank=True, null=True, verbose_name='Описание')
    is_active = models.BooleanField(default=True, verbose_name='Активна')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tariff_addons'
        verbose_name = 'Доп. услуга тарифа'
        verbose_name_plural = 'Доп. услуги тарифов'

    def __str__(self):
        return self.name


class TariffAddonPrice(models.Model):
    """
    Цена конкретной доп. услуги для конкретного тарифа (срока подписки).
    addon должен входить в tariff.plan.addons — иначе доступность (план) и
    цена (тариф) расходятся; проверяется в clean().
    """
    tariff = models.ForeignKey(Tariff, on_delete=models.CASCADE, related_name='addon_prices')
    addon = models.ForeignKey(TariffAddon, on_delete=models.PROTECT, related_name='tariff_prices')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Цена')

    class Meta:
        db_table = 'tariff_addon_prices'
        verbose_name = 'Цена доп. услуги тарифа'
        verbose_name_plural = 'Цены доп. услуг тарифов'
        unique_together = ('tariff', 'addon')

    def __str__(self):
        return f"{self.addon.name} — {self.tariff.name}: {self.price}"

    def clean(self):
        if self.tariff_id and self.addon_id and not self.tariff.plan.addons.filter(pk=self.addon_id).exists():
            raise ValidationError({
                'addon': _('Эта услуга не входит в список доступных услуг плана данного тарифа')
            })


class User(AbstractUser):
    """
    Кастомная модель пользователя (владелец отеля либо его сотрудник-менеджер)
    """
    ROLE_CHOICES = [
        ('owner', 'Владелец'),
        ('manager', 'Менеджер'),
    ]

    NOTIFICATION_CATEGORIES = MANAGER_NOTIFICATION_CATEGORIES

    # Переопределяем email из AbstractUser (там blank=True, не unique) —
    # обязателен и уникален для всех пользователей (владельцев и менеджеров),
    # чтобы можно было логиниться по email наравне с username
    # (CustomTokenObtainPairSerializer резолвит email -> username).
    email = models.EmailField(unique=True, verbose_name='Email')

    phone = models.CharField(
        max_length=20, blank=True, null=True, validators=[validate_phone], verbose_name='Телефон'
    )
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
    restrict_to_assigned_locations = models.BooleanField(
        default=False, verbose_name='Ограничить менеджера назначенными отелями/юнитами',
        help_text='Имеет смысл только для менеджера. По умолчанию (выключено) — доступ ко всем отелям/'
                   'юнитам владельца, как сейчас. Включено — только к тем, что явно выданы через '
                   'ManagerHotelAccess/ManagerUnitAccess.'
    )
    manager_notification_categories = models.JSONField(
        default=_default_manager_notification_categories, blank=True,
        verbose_name='Категории уведомлений, доступные менеджеру',
        help_text='Имеет смысл только для менеджера (см. User.NOTIFICATION_CATEGORIES). По умолчанию — '
                   'все применимые категории; владелец может сузить список в notifications/StaffSerializer.'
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

    # Локализация/финансы — единая точка правды на весь аккаунт (Hotel/Unit
    # наследуют, если у них самих не задано явно — см. Hotel.get_effective()/
    # Unit.get_effective()). Валюта переопределению на отеле/юните не
    # подлежит вовсе (переехала сюда полностью): один RatePlan может быть
    # подключён к юнитам разных отелей одного владельца, и цена периода
    # (RatePlanPeriod.price) должна однозначно пониматься в одной валюте.
    timezone = models.CharField(
        max_length=50, default='Europe/Moscow', validators=[validate_timezone_name],
        verbose_name='Часовой пояс',
        help_text='Значение по умолчанию для отелей/единиц, у которых часовой пояс не '
                   'переопределён явно (у объектов в другом регионе можно переопределить).'
    )
    currency = models.CharField(
        max_length=3, choices=CURRENCY_CHOICES, default='RUB', verbose_name='Валюта',
        help_text='Единая валюта на весь аккаунт — используется во всех тарифах и платежах, '
                   'переопределение на отеле/юните не предусмотрено.'
    )
    language = models.CharField(
        max_length=10, choices=LANGUAGE_CHOICES, default='ru', verbose_name='Язык',
        help_text='Значение по умолчанию для отелей/единиц, у которых язык не переопределён явно.'
    )
    check_in_time = models.TimeField(
        default='14:00:00', verbose_name='Время заезда по умолчанию',
        help_text='Значение по умолчанию для отелей/единиц, у которых время заезда не '
                   'переопределено явно.'
    )
    check_out_time = models.TimeField(
        default='12:00:00', verbose_name='Время выезда по умолчанию',
        help_text='Значение по умолчанию для отелей/единиц, у которых время выезда не '
                   'переопределено явно.'
    )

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
    credit_enabled = models.BooleanField(
        default=True,
        verbose_name='Кредит включён',
        help_text='Главный переключатель всей долговой системы для этого владельца — единственная '
                   'точка правды (эталон), абстрагирующая новый функционал (2026-09) от прежнего. '
                   'Включён по умолчанию у всех владельцев. Выключено — поведение как до перехода на '
                   'долги: тариф оплачивается '
                   'только через провайдера/баланс целиком, автопродление при нехватке баланса просто '
                   'не создаёт платёж и уведомляет (subscription_autorenew_failed), долг по сервисному '
                   'сбору за ручные брони не начисляется НИКОГДА (даже если у '
                   'PlatformCommission.charge_service_fee_debt_for_manual_bookings стоит галка — эта '
                   'галка работает только как дополнительное условие, а не самостоятельный переключатель), '
                   'доп. услуги тарифа активируются только немедленной оплатой (см. '
                   'payments.services.create_addon_activation_payment), опция "в долг" для них недоступна. '
                   'Включено — доступны опция оплаты тарифа в долг, гибрид баланс+долг при автопродлении, '
                   'начисление долга по сервисному сбору (если ещё и комиссия это разрешает), активация '
                   'доп. услуг в долг. Уже начисленный долг/лимит блокировки/погашение от этого флага не '
                   'зависят — существующий долг остаётся видимым и погашаемым независимо от текущего '
                   'значения переключателя.'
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

    # Дети — дефолт на весь аккаунт, вершина цепочки наследования
    # Unit → UnitCategory → Hotel → User, см. bookings.utils.get_effective_child_settings.
    # Единый диапазон: младше age_from — бесплатно, age_from..age_to
    # включительно — по детской цене, старше age_to — как взрослый.
    # age_from=0 — бесплатного размещения нет, детская цена с рождения.
    child_price_age_from = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст от (лет)',
        help_text='Пусто — не настроено (дети тарифицируются как взрослые). Младше этого '
                   'возраста — бесплатно. 0 — бесплатного размещения нет, детская цена с рождения.'
    )
    child_price_age_to = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Детская цена — возраст до (лет, включительно)'
    )

    class Meta:
        db_table = 'users'
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.username

    def clean(self):
        from core.utils import validate_child_age_settings
        validate_child_age_settings(self.child_price_age_from, self.child_price_age_to)

        if self.auto_renew and self.tariff_id and self.tariff.is_trial:
            raise ValidationError({
                'auto_renew': _('Автопродление недоступно для пробного тарифа')
            })

    def has_active_subscription(self):
        return bool(self.subscription_expires_at and self.subscription_expires_at > timezone.now())

    def is_debt_blocked(self):
        """
        Блокировка по совокупному долгу (TariffDebt + ServiceFeeDebt,
        оба реестра сразу — уточнение по итогам обсуждения архитектуры,
        см. payments.services.get_total_outstanding_debt) — тот же эффект,
        что у истёкшей подписки (core.permissions.HasActiveSubscription).
        Без тарифа лимит не определён — не блокируем.
        """
        if not self.tariff_id:
            return False
        from payments.services import get_total_outstanding_debt

        return get_total_outstanding_debt(self) >= abs(self.tariff.negative_balance_limit)

    @property
    def effective_owner(self):
        """
        Чей это аккаунт по факту: сам владелец, либо владелец аккаунта,
        если это менеджер. Менеджер не имеет собственного тарифа/баланса/
        подписки — вся работа с данными и проверка подписки должны идти
        через это свойство, а не напрямую через self.
        """
        return self.account_owner or self

    def get_accessible_hotels(self):
        """
        Отели, доступные пользователю. Владельцу (и менеджеру без
        restrict_to_assigned_locations) — все отели effective_owner, как
        сейчас. Ограниченному менеджеру — только явно выданные через
        ManagerHotelAccess. Отложенный импорт hotels.models — чтобы accounts
        не зависел от hotels на уровне модуля (зависимость и так уже есть в
        обратную сторону, через Hotel.user).
        """
        from hotels.models import Hotel
        owner = self.effective_owner
        qs = Hotel.objects.filter(user=owner)
        if self.role == 'manager' and self.restrict_to_assigned_locations:
            qs = qs.filter(manager_access__manager=self)
        return qs

    def get_accessible_units(self):
        """
        Юниты, доступные пользователю — та же логика, что и у
        get_accessible_hotels(), плюс: доступ к отелю даёт доступ ко всем
        его юнитам, а самостоятельные (без отеля) юниты и точечные
        разрешения внутри отеля выдаются напрямую через ManagerUnitAccess.
        """
        from django.db.models import Q
        from units.models import Unit
        owner = self.effective_owner
        qs = Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner))
        if self.role == 'manager' and self.restrict_to_assigned_locations:
            qs = qs.filter(Q(manager_access__manager=self) | Q(hotel__manager_access__manager=self)).distinct()
        return qs

    def generate_public_key(self):
        """Генерирует (перевыпускает) публичный ключ для виджета бронирования."""
        self.public_key = uuid.uuid4().hex
        self.save(update_fields=['public_key'])
        return self.public_key

    @property
    def avatar_url(self):
        upload = self.uploads.filter(media_type='image').first()
        return absolute_media_url(upload.file) if upload and upload.file else None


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


class UserTariffAddon(models.Model):
    """
    Эпизод подключения доп. услуги тарифа владельцем. Не просто вкл/выкл-
    флаг — каждое включение (после предыдущего отключения) создаёт НОВУЮ
    строку, чтобы история переключений была видна целиком.
    is_active = (deactivated_at is None).

    Включение сразу начисляет TariffDebt на месячную стоимость услуги
    (payments.services.activate_tariff_addon). Отключение в ТОТ ЖЕ
    календарный день, пока начисленный долг ещё не погашен, — аннулирует
    этот долг целиком (payments.services.deactivate_tariff_addon) —
    защита от накрутки долга частым переключением. Отключение позже —
    долг остаётся.
    """
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tariff_addons')
    addon = models.ForeignKey(TariffAddon, on_delete=models.PROTECT, related_name='user_subscriptions')
    activated_at = models.DateTimeField(auto_now_add=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    debt = models.ForeignKey(
        'payments.TariffDebt', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='addon_activation',
        help_text='Долг, начисленный ИМЕННО этим включением (если отключить в тот же день — удаляется).'
    )

    class Meta:
        db_table = 'user_tariff_addons'
        verbose_name = 'Доп. услуга владельца'
        verbose_name_plural = 'Доп. услуги владельцев'
        ordering = ['-activated_at']

    def __str__(self):
        return f"{self.owner.username} — {self.addon.name}"

    @property
    def is_active(self):
        return self.deactivated_at is None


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
