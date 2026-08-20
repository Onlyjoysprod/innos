import random
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from core.constants import CURRENCY_CHOICES, DOCUMENT_TYPE_CHOICES, GENDER_CHOICES
from core.validators import validate_phone

User = get_user_model()


class Guest(models.Model):
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='guests',
        verbose_name='Добавлен пользователем'
    )
    first_name = models.CharField(max_length=100, verbose_name='Имя')
    last_name = models.CharField(max_length=100, verbose_name='Фамилия')
    middle_name = models.CharField(max_length=100, blank=True, null=True, verbose_name='Отчество')
    email = models.EmailField(
        blank=True, default='', verbose_name='Email',
        help_text='Обязателен только для контактного гостя брони (BookingGuest.is_main) — '
                   'см. BookingGuest.clean(). У остальных гостей может быть пустым.'
    )
    phone = models.CharField(
        max_length=20, blank=True, default='', validators=[validate_phone], verbose_name='Телефон',
        help_text='Обязателен только для контактного гостя брони (BookingGuest.is_main) — '
                   'см. BookingGuest.clean(). У остальных гостей может быть пустым. Валидатор '
                   'на пустое значение не срабатывает (Django пропускает валидаторы поля для '
                   'значений из empty_values).'
    )
    date_of_birth = models.DateField(blank=True, null=True, verbose_name='Дата рождения')
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True, null=True, verbose_name='Пол')
    citizenship = models.CharField(
        max_length=100, blank=True, null=True, verbose_name='Гражданство',
        help_text='Страна гражданства — для передачи данных в МВД (требуется по всем гостям, не только '
                   'иностранным — единая форма без разделения по гражданству)'
    )
    document_type = models.CharField(
        max_length=30, choices=DOCUMENT_TYPE_CHOICES, blank=True, null=True, verbose_name='Тип документа'
    )
    document_number = models.CharField(max_length=50, blank=True, null=True, verbose_name='Номер документа')
    document_issue_date = models.DateField(blank=True, null=True, verbose_name='Дата выдачи документа')
    comment = models.TextField(blank=True, null=True, verbose_name='Комментарий')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'guests'
        verbose_name = 'Гость'
        verbose_name_plural = 'Гости'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email']),
            models.Index(fields=['phone']),
        ]

    # Поля, обязательные не на уровне модели (бронь заводится по минимуму —
    # имя/email/телефон, остальное добирается позже), а для готовности к
    # передаче данных в МВД (см. BookingSerializer.get_guest_registration_status,
    # bookings.utils.get_occupancy_by_unit). Единая форма для всех гостей,
    # не только иностранных — гостю без отчества staff проставляет "-"
    # вручную, здесь это просто непустое значение, как и остальные поля.
    REGISTRATION_REQUIRED_FIELDS = [
        'middle_name', 'date_of_birth', 'gender', 'citizenship',
        'document_type', 'document_number', 'document_issue_date',
    ]

    def __str__(self):
        return f"{self.last_name} {self.first_name} ({self.email})"

    def get_full_name(self):
        """Возвращает полное имя гостя"""
        return f"{self.last_name} {self.first_name}".strip()

    def is_registration_data_complete(self):
        """Готовы ли данные гостя к передаче в МВД — все REGISTRATION_REQUIRED_FIELDS заполнены."""
        return all(getattr(self, field) for field in self.REGISTRATION_REQUIRED_FIELDS)

    def clean(self):
        if bool(self.document_type) != bool(self.document_number):
            raise ValidationError(_('document_type и document_number — оба или ни одного'))
        # created_by (если задан) — всегда владелец аккаунта, не менеджер
        # (см. GuestViewSet.perform_create: created_by=resolve_owner_for_write),
        # поэтому его timezone и есть эффективный часовой пояс — без
        # дополнительного обращения к effective_owner.
        from core.tz import local_today
        tz_name = self.created_by.timezone if self.created_by_id else timezone.get_current_timezone_name()
        today = local_today(tz_name)
        if self.date_of_birth and self.date_of_birth > today:
            raise ValidationError({'date_of_birth': _('Дата рождения не может быть в будущем')})
        if self.document_issue_date and self.document_issue_date > today:
            raise ValidationError({'document_issue_date': _('Дата выдачи документа не может быть в будущем')})


class Booking(models.Model):
    STATUS_CHOICES = [
        ('awaiting_payment', 'Ожидает оплату'),
        ('pending', 'Ожидает подтверждения'),
        ('confirmed', 'Подтверждено'),
        ('canceled', 'Отменено'),
        ('completed', 'Завершено'),
    ]
    SOURCE_CHOICES = [
        ('owner', 'Владелец/менеджер'),
        ('widget', 'Публичный виджет'),
        ('channel', 'Внешний канал продаж'),
    ]

    booking_number = models.CharField(
        max_length=20, unique=True, editable=False, blank=True, db_index=True,
        verbose_name='Номер брони',
        help_text='Формат BK-<год>-<6 случайных цифр>, генерируется автоматически при создании. '
                   'Случайный (не порядковый) специально — чтобы не выдавать реальный объём '
                   'бронирований по номеру, показанному гостю.'
    )
    source = models.CharField(
        max_length=10, choices=SOURCE_CHOICES, default='owner', verbose_name='Источник брони'
    )
    is_manual = models.BooleanField(
        default=False,
        verbose_name='Создано вручную (без оплаты через сервис)',
        help_text='Гость платит владельцу напрямую, мимо сервиса — например, привёл своего клиента'
    )

    unit = models.ForeignKey(
        'units.Unit',
        on_delete=models.PROTECT,
        related_name='bookings',
        verbose_name='Бронируемая единица'
    )
    check_in = models.DateField(verbose_name='Дата заезда')
    check_out = models.DateField(verbose_name='Дата выезда')
    guests_count = models.PositiveIntegerField(default=1, verbose_name='Количество гостей')
    rate_plan = models.ForeignKey(
        'rateplans.RatePlan', on_delete=models.PROTECT, null=True, blank=True,
        related_name='bookings', verbose_name='Тарифный план',
        help_text='Обязателен для обычной брони (не ручной) — по нему считается цена. '
                   'Для ручной брони опционален — можно выбрать тариф, чтобы взять из него '
                   'базовую цену и применить price_adjustment_type/price_adjustment_value, либо не указывать вовсе.'
    )
    price_adjustment_type = models.CharField(
        max_length=10, choices=[('percent', 'Процент'), ('fixed', 'Фиксированная сумма')],
        default='percent', verbose_name='Тип наценки/скидки',
    )
    price_adjustment_value = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Наценка/скидка',
        help_text='Только для ручных броней с выбранным rate_plan. Положительное значение — '
                   'скидка (уменьшает цену), отрицательное — наценка — та же конвенция, что и у '
                   'RatePlan.price_adjustment_percent. При price_adjustment_type=percent — проценты, '
                   'при fixed — сумма в валюте.'
    )
    requested_early_checkin = models.BooleanField(default=False, verbose_name='Запрошен ранний заезд')
    early_checkin_hours = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Ранний заезд — часов',
        help_text='Обязательно при rate_plan.early_checkin_mode=hourly'
    )
    early_checkin_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Доплата за ранний заезд',
        help_text='Считается автоматически по правилам тарифа (read-only)'
    )
    requested_late_checkout = models.BooleanField(default=False, verbose_name='Запрошен поздний выезд')
    late_checkout_hours = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Поздний выезд — часов',
        help_text='Обязательно при rate_plan.late_checkout_mode=hourly'
    )
    late_checkout_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Доплата за поздний выезд',
        help_text='Считается автоматически по правилам тарифа (read-only)'
    )
    total_price = models.DecimalField(max_digits=10, decimal_places=2, default=0, verbose_name='Итоговая цена')
    currency = models.CharField(
        max_length=3, choices=CURRENCY_CHOICES, default='RUB', editable=False, verbose_name='Валюта',
        help_text='Снэпшот accounts.User.currency владельца юнита на момент СОЗДАНИЯ брони — не '
                   'пересчитывается позже, чтобы смена валюты аккаунта задним числом не переобозначала '
                   'уже совершённые суммы (total_price/paid_amount и т.п.) в другой валюте.'
    )
    guest_access_token = models.UUIDField(
        null=True, blank=True, unique=True, default=None,
        verbose_name='Токен доступа гостя',
        help_text='Только для броней с публичного виджета (source=widget) — позволяет '
                   'гостю без авторизации посмотреть/оплатить свою бронь'
    )
    widget = models.ForeignKey(
        'widget.Widget', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bookings', verbose_name='Виджет',
        help_text='Через какой конкретно виджет создана бронь (только для source=widget)'
    )
    channel_connection = models.ForeignKey(
        'sales_channels.ChannelConnection', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bookings', verbose_name='Подключение канала продаж',
        help_text='Через какое конкретно подключение (и, соответственно, через какой канал — '
                   'Яндекс.Путешествия и т.п.) создана бронь (только для source=channel), см. '
                   'sales_channels.webhooks.channel_webhook'
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='Статус')
    CANCELLATION_REASON_CHOICES = [
        ('owner', 'Отменено владельцем/менеджером'),
        ('expired', 'Автоматически — не оплачено в срок'),
        ('payment_failed', 'Автоматически — платёж не прошёл'),
    ]
    cancellation_reason = models.CharField(
        max_length=20, choices=CANCELLATION_REASON_CHOICES, null=True, blank=True,
        verbose_name='Причина отмены',
        help_text='Заполняется только при status=canceled — вручную владельцем/менеджером или '
                   'автоматически по таймауту оплаты (bookings.services.expire_unpaid_bookings)'
    )
    cancellation_comment = models.TextField(
        blank=True, null=True, verbose_name='Комментарий к отмене',
        help_text='Необязательная заметка владельца/менеджера — почему бронь отменена (например '
                   '«создана по ошибке»). Только для ручной отмены (POST /bookings/{id}/cancel/), '
                   'чисто информационная — ни на что не влияет. Автоматическая отмена (expired/'
                   'payment_failed) её не заполняет.'
    )
    cancellation_requested_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Запрошена отмена (канал продаж)',
        help_text='Только для source=channel — владелец запросил отмену (гость обратился к нему '
                   'напрямую), см. bookings.services.request_channel_booking_cancellation. Сама бронь '
                   'при этом ещё НЕ отменена — поддержка обрабатывает запрос вручную (возврат в канале, '
                   'затем отмена здесь суперпользователем).'
    )
    owner_settlement_amount_at_cancellation = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name='Сумма к возврату гостю по правилам тарифа (на момент отмены)',
        help_text='Снэпшот get_cancellation_preview(booking)["owner_settlement_amount"] РОВНО в момент '
                   'реальной отмены (см. bookings.services.cancel_booking) — сколько владелец ДОЛЖЕН БЫЛ '
                   'вернуть гостю по правилам аннуляции тарифа на ту дату. Заполняется только при '
                   'status=canceled, null для остальных статусов. Не пересчитывается позже (дни до заезда '
                   'и т.п. на момент отмены уже не совпадают с текущими — живой пересчёт постфактум дал бы '
                   'неверную цифру, тот же принцип, что и у guarantee_notice-снэпшота при создании брони). '
                   'Не путать с manual_refunded_amount — сколько владелец ФАКТИЧЕСКИ отметил как '
                   'возвращённое (см. record_manual_refund) — это может отличаться, владелец не обязан '
                   'следовать этой сумме буквально.'
    )
    manual_refund_amount_at_cancellation = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        verbose_name='Возвращено гостю в рамках аннуляции (снэпшот)',
        help_text='Снэпшот суммы amount, переданной в record_manual_refund(at_cancellation=True) — '
                   'сколько владелец ФАКТИЧЕСКИ отметил как возвращённое именно в рамках отмены брони. '
                   'Заполняется только явным флагом at_cancellation при вызове POST /bookings/{id}/'
                   'record_manual_refund/ и не пересчитывается позже. Не путать с manual_refunded_amount — '
                   'та агрегация суммирует Payment.refunded_amount по ВСЕМ manual-платежам брони, включая '
                   'возвраты, отмеченные отдельной кнопкой на странице брони вне отмены (не имеющие '
                   'отношения к аннуляции), поэтому не годится для отображения "возвращено при отмене".'
    )
    actual_check_in_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Фактическое время заезда',
        help_text='Проставляется через POST /bookings/{id}/check_in/ — отметка ресепшена, '
                   'что гость физически заселился'
    )
    actual_check_out_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Фактическое время выезда',
        help_text='Проставляется через POST /bookings/{id}/check_out/ — переводит бронь в completed'
    )
    comment = models.TextField(blank=True, null=True, verbose_name='Комментарий')
    auto_send_guest_emails = models.BooleanField(
        default=True, verbose_name='Автоматическая отправка писем гостю',
        help_text='Гасит автоматические письма контактному гостю о создании/подтверждении/отмене/'
                   'просрочке или провале оплаты брони (bookings.notifications) — не влияет на ручную '
                   'отправку через POST /bookings/{id}/send_guest_email/, та шлёт всегда. По умолчанию '
                   'включено везде (в т.ч. виджет/каналы продаж — они это поле не передают); при '
                   'ручном создании брони владелец может сразу выключить.'
    )
    guarantee_required = models.BooleanField(
        default=False, verbose_name='Гарантия требовалась при создании',
        help_text='Снимок rate_plan.guarantee_type на момент СОЗДАНИЯ брони — не пересчитывается, '
                   'если тариф потом изменят. Чисто информационное поле для владельца '
                   '(см. bookings.utils.get_booking_guarantee_notice).'
    )
    guarantee_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name='Сумма гарантии при создании',
        help_text='Актуальна только при guarantee_required=True'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'bookings'
        verbose_name = 'Бронирование'
        verbose_name_plural = 'Бронирования'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(check_out__gt=models.F('check_in')),
                name='check_out_after_check_in'
            )
        ]

    def __str__(self):
        return f"Бронь {self.booking_number or f'#{self.id}'} - {self.unit.name}"

    def clean(self):
        """
        Единица должна явно продаваться по выбранному тарифу (иметь активный
        RatePlanPeriod с ценой и не быть закрыта на бронь через
        RatePlanRestriction.sales_closed) на весь запрошенный период — иначе
        бронь получится по цене 0₽ за непокрытые дни, что недопустимо. Это
        страховка на уровне модели: тот же чек уже есть в
        BookingSerializer.validate(), но здесь он защищает и прямое создание
        через ORM/admin/сид-скрипты, минуя API.

        Проверка покрытия ценой — только при СОЗДАНИИ (self.pk is None), не
        при каждом save() существующей брони. save() вызывает full_clean()
        безусловно, а брони меняют статус многократно после создания
        (confirm/cancel/check_in/check_out/add_guest и т.п.) — если бы
        проверка выполнялась и здесь, удаление/изменение цен в тарифе ПОСЛЕ
        создания брони (например, очистка цен в шахматке) сделало бы такую
        бронь навечно неотменяемой/неподтверждаемой: любой следующий save()
        падал бы с "не продаётся по тарифу", хотя на момент создания всё
        было корректно. Для изменения самих дат/юнита/тарифа на
        существующей броне (resize) актуальность покрытия ценой всё равно
        проверяется — но на уровне BookingSerializer.validate(), а не здесь.

        Правило зависит от НАЛИЧИЯ rate_plan у брони, а не от is_manual —
        ручная бронь может использовать rate_plan как базу цены (с наценкой/
        скидкой поверх), и тогда покрытие ценой у неё должно проверяться
        точно так же, как у любой другой. is_manual=True лишь означает, что
        rate_plan необязателен (гость платит владельцу напрямую по своей,
        не обязательно совпадающей с тарифом цене) — если его в итоге нет,
        проверять действительно нечего.

        Вместимость (guests_count <= adult_capacity + child_capacity), в
        отличие от проверки покрытия ценой выше, действует всегда, включая
        ручные и канальные (source=channel) брони — это физическое
        ограничение номера, а не про тариф. Разбивка на "взрослых мест" и
        "детских мест" (validate_occupancy) точнее, но требует знать состав
        гостей по BookingGuest — тех ещё нет в момент Booking.save()
        (создаются following), поэтому здесь только грубая суммарная
        проверка; точная — в BookingSerializer.validate()/WidgetBookingCreateSerializer.validate()/add_guest.
        """
        if self.unit_id and self.guests_count is not None and self.guests_count > self.unit.total_capacity:
            raise ValidationError({
                'guests_count': _('«%(unit)s»: вместимость %(capacity)s, запрошено гостей %(guests)s') % {
                    'unit': self.unit.name, 'capacity': self.unit.total_capacity, 'guests': self.guests_count,
                }
            })
        # Обязателен rate_plan только при СОЗДАНИИ и только для не-ручной
        # брони (ручная может обойтись без него вовсе). У уже существующей
        # не-ручной брони его можно снять (явный rate_plan=None) при переносе
        # на юнит/даты, которые не покрывает ни один тариф — см.
        # BookingSerializer.validate() ровно той же логики (там rate_plan
        # обязателен тоже только при self.instance is None).
        if not self.is_manual and self.pk is None and not self.rate_plan_id:
            raise ValidationError({'rate_plan': _('Для обычной брони нужно выбрать тарифный план')})
        # А вот проверка покрытия ценой ниже зависит только от того, есть ли
        # rate_plan, а не от is_manual — см. docstring выше.
        if self.rate_plan_id and self.pk is None and self.unit_id and self.check_in and self.check_out and self.check_out > self.check_in:
            from .utils import find_unavailable_dates
            unavailable = find_unavailable_dates(self.rate_plan, self.unit, self.check_in, self.check_out)
            if unavailable:
                preview = ', '.join(d.isoformat() for d in unavailable[:5])
                suffix = '...' if len(unavailable) > 5 else ''
                raise ValidationError(
                    _('«%(unit)s» не продаётся по тарифу «%(rate_plan)s» на выбранные даты '
                      '(недоступны: %(preview)s%(suffix)s)') % {
                        'unit': self.unit.name, 'rate_plan': self.rate_plan.name,
                        'preview': preview, 'suffix': suffix,
                    }
                )

    @staticmethod
    def generate_booking_number():
        """
        Случайный (не порядковый) 6-значный номер в пределах текущего года —
        пространство 10**6 значений в год, коллизии маловероятны, но не
        исключены, поэтому с повторной попыткой при совпадении.
        """
        year = timezone.now().year
        for _ in range(20):
            candidate = f'BK-{year}-{random.randint(0, 999999):06d}'
            if not Booking.objects.filter(booking_number=candidate).exists():
                return candidate
        raise RuntimeError('Не удалось сгенерировать уникальный номер брони')

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        if not self.booking_number:
            self.booking_number = self.generate_booking_number()
        self.full_clean()
        if not self.total_price:
            self.total_price = self.calculate_total_price()
        if is_new:
            self.currency = self.unit.user.currency
            self.guarantee_required = bool(self.rate_plan_id and self.rate_plan.guarantee_type == 'prepayment')
            self.guarantee_amount = (
                self.rate_plan.calculate_guarantee_amount(self.unit, self.check_in, self.total_price)
                if self.guarantee_required else Decimal('0')
            )
        super().save(*args, **kwargs)

    def get_bookable_object(self):
        return self.unit

    def calculate_total_price(self):
        from .utils import calculate_price_for_period
        return calculate_price_for_period(self.rate_plan, self.unit, self.check_in, self.check_out)

    def get_paid_amount(self):
        """
        Оплачено владельцу напрямую (manual) — то же самое, что
        get_manual_paid_amount(), просто под именем, которое ожидает API
        (BookingSerializer.paid_amount). Оплаченный сервисный сбор сюда
        НЕ входит — он часть total_price, но не paid_amount, см. отдельно
        get_service_fee_paid_amount(). get_amount_due()/get_overpaid_amount()
        учитывают обе части вместе.
        """
        return self.get_manual_paid_amount()

    def get_manual_paid_amount(self):
        """Оплачено владельцу напрямую (мимо сервиса), за вычетом уже возвращённого им самим."""
        from decimal import Decimal
        from django.db.models import Sum, F
        return self.payments.filter(
            status='paid', payment_type='manual'
        ).aggregate(s=Sum(F('amount') - F('refunded_amount')))['s'] or Decimal('0')

    def get_service_fee_paid_amount(self):
        """
        Оплаченный сервисный сбор (Payment.status=paid, payment_type='service_fee') —
        входит в get_paid_amount() (учитывается платформой на общих основаниях
        с manual-деньгами), но пригождается и отдельно — чисто информационно,
        чтобы фронт мог показать, какая часть paid_amount ушла именно сбором.
        Уже возвращённый сбор сюда не попадает — возврат переводит статус в
        'refunded', а не 'paid' (см. Payment.process_refund), так что
        refunded_amount для него отдельно вычитать не нужно.
        """
        from decimal import Decimal
        from django.db.models import Sum
        return self.payments.filter(
            status='paid', payment_type='service_fee'
        ).aggregate(s=Sum('amount'))['s'] or Decimal('0')

    def get_manual_refunded_amount(self):
        """Сколько владелец уже отметил как возвращённое гостю напрямую (см. record_manual_refund)."""
        from decimal import Decimal
        from django.db.models import Sum
        return self.payments.filter(
            payment_type='manual'
        ).aggregate(s=Sum('refunded_amount'))['s'] or Decimal('0')

    def get_amount_due(self):
        """
        Остаток к оплате — total_price за вычетом уже оплаченного, не меньше 0.
        Учитывает ОБЕ части: paid_amount (manual) и оплаченный сервисный сбор —
        хотя на фронте они показываются раздельно, гость не должен доплачивать
        то, что уже прошло через сбор.
        """
        from decimal import Decimal
        settled = self.get_paid_amount() + self.get_service_fee_paid_amount()
        return max(self.total_price - settled, Decimal('0'))

    def get_overpaid_amount(self):
        """
        Переплата — оплачено больше (manual + сервисный сбор вместе), чем
        сейчас стоит бронь (total_price уменьшился после редактирования:
        сняли гостя/услугу, сократили даты). Не возвращается автоматически —
        только для отображения владельцу ("к возврату"), возврат — отдельное
        явное действие.
        """
        from decimal import Decimal
        settled = self.get_paid_amount() + self.get_service_fee_paid_amount()
        return max(settled - self.total_price, Decimal('0'))


class BookingGuest(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='booking_guests')
    guest = models.ForeignKey(
        Guest, on_delete=models.PROTECT, null=True, blank=True, related_name='booking_guests',
        help_text='Пусто — гость-ребёнок без своего профиля (только возраст, см. child_age); '
                   'обязателен для основного гостя (is_main=True). PROTECT — гостя, привязанного '
                   'к брони, нельзя удалить из справочника (важно для истории/отчётности МВД), '
                   'см. GuestViewSet.destroy.'
    )
    is_main = models.BooleanField(
        default=False, verbose_name='Основной (контактный) гость',
        help_text='Ровно один на бронь (обеспечивается BookingGuest.save() — назначение нового '
                   'снимает флаг с предыдущего). Это же и "контактный" гость: только его email/'
                   'телефон обязательны (см. Guest.email/phone, BookingGuest.clean()), только ему '
                   'уходят письма о статусе брони (bookings.notifications) и он же источник '
                   'контактов для платежа сервисного сбора (payments.services).'
    )
    child_age = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name='Возраст ребёнка (лет), если гость — ребёнок',
        help_text='Заполнено — цена за ночь для этого гостя считается отдельно '
                   '(bookings.utils.get_child_nightly_price), не входит в базовую цену юнита'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking_guests'
        verbose_name = 'Гость бронирования'
        verbose_name_plural = 'Гости бронирования'
        unique_together = ('booking', 'guest')

    def __str__(self):
        return f"{self.guest} ({self.booking})" if self.guest_id else f"Ребёнок {self.child_age} лет ({self.booking})"

    def clean(self):
        if self.guest_id is None and self.child_age is None:
            raise ValidationError(_('Нужно указать guest (взрослый гость) или child_age (ребёнок без профиля)'))
        if self.is_main:
            if self.guest_id is None:
                raise ValidationError({'guest': _('Основной гость брони обязателен и не может быть ребёнком')})
            if self.child_age is not None:
                raise ValidationError({'child_age': _('Основной гость брони не может быть ребёнком')})
            if self.guest_id and (not self.guest.email or not self.guest.phone):
                raise ValidationError(
                    {'guest': _('У контактного гостя брони должны быть заполнены email и телефон')}
                )
        if self.child_age is not None and self.booking_id:
            from .utils import get_max_child_age
            max_age = get_max_child_age(self.booking.unit)
            if not (0 <= self.child_age <= max_age):
                raise ValidationError({
                    'child_age': _('Возраст ребёнка должен быть от 0 до %(max_age)s лет') % {'max_age': max_age}
                })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        if self.is_main:
            # Ровно один контактный гость на бронь — назначение нового
            # автоматически снимает флаг с предыдущего, а не требует
            # отдельного шага/ошибки валидации от вызывающего кода. Работает
            # одинаково для всех точек входа (add_guest, set_main_guest,
            # виджет, ручное создание, импорт с канала продаж, admin).
            BookingGuest.objects.filter(booking_id=self.booking_id, is_main=True).exclude(pk=self.pk).update(
                is_main=False
            )


class BookingService(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='booking_services')
    service = models.ForeignKey('services.Service', on_delete=models.CASCADE, related_name='booking_services')
    quantity = models.PositiveIntegerField(default=1, verbose_name='Количество')
    price_at_booking = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='Цена на момент бронирования')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking_services'
        verbose_name = 'Услуга бронирования'
        verbose_name_plural = 'Услуги бронирования'
        unique_together = ('booking', 'service')

    def __str__(self):
        return f"{self.service.name} x{self.quantity} ({self.booking})"