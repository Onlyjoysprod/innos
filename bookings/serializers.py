# bookings/serializers.py

from decimal import Decimal

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field, inline_serializer
from core.constants import BOOKING_PAYMENT_TYPE_CHOICES
from .models import Guest, Booking, BookingGuest, BookingService
from services.models import Service


class GuestSerializer(serializers.ModelSerializer):
    """Сериализатор для гостя"""
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = Guest
        fields = [
            'id', 'first_name', 'last_name', 'middle_name', 'full_name',
            'email', 'phone', 'date_of_birth', 'gender', 'citizenship',
            'document_type', 'document_number', 'document_issue_date', 'comment',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_full_name(self, obj) -> str:
        return obj.get_full_name()

    def validate(self, data):
        import datetime

        document_type = data.get('document_type', getattr(self.instance, 'document_type', None))
        document_number = data.get('document_number', getattr(self.instance, 'document_number', None))
        if bool(document_type) != bool(document_number):
            raise serializers.ValidationError(_('document_type и document_number — оба или ни одного'))

        today = datetime.date.today()
        date_of_birth = data.get('date_of_birth', getattr(self.instance, 'date_of_birth', None))
        if date_of_birth and date_of_birth > today:
            raise serializers.ValidationError({'date_of_birth': _('Дата рождения не может быть в будущем')})
        document_issue_date = data.get('document_issue_date', getattr(self.instance, 'document_issue_date', None))
        if document_issue_date and document_issue_date > today:
            raise serializers.ValidationError(
                {'document_issue_date': _('Дата выдачи документа не может быть в будущем')}
            )

        # Гость уже назначен контактным (BookingGuest.is_main=True) хотя бы
        # в одной брони — нельзя очистить ему email/телефон через обычное
        # редактирование профиля, иначе сломается инвариант "у контактного
        # гостя есть контакты" (см. BookingGuest.clean() — там та же
        # проверка, но только в момент сохранения BookingGuest, а не Guest).
        if self.instance and self.instance.booking_guests.filter(is_main=True).exists():
            email = data.get('email', self.instance.email)
            phone = data.get('phone', self.instance.phone)
            if not email or not phone:
                raise serializers.ValidationError(
                    _('Этот гость назначен контактным в брони — нельзя очистить email/телефон')
                )
        return data


class BookingGuestSerializer(serializers.ModelSerializer):
    """Сериализатор для гостя в бронировании"""
    guest_data = GuestSerializer(source='guest', read_only=True)
    guest_id = serializers.PrimaryKeyRelatedField(
        source='guest',
        queryset=Guest.objects.all(),
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = BookingGuest
        fields = ['id', 'guest_id', 'guest_data', 'is_main', 'child_age']
        read_only_fields = ['id']


class BookingGuestInputSerializer(serializers.Serializer):
    """Один элемент поля BookingSerializer.guests — взрослый (guest_id) и/или ребёнок (child_age)."""
    guest_id = serializers.PrimaryKeyRelatedField(
        queryset=Guest.objects.all(), required=False, allow_null=True, default=None
    )
    child_age = serializers.IntegerField(required=False, allow_null=True, min_value=0, default=None)


class BookingServiceSerializer(serializers.ModelSerializer):
    """Сериализатор для услуги в бронировании"""
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(
        source='service.price',
        max_digits=10,
        decimal_places=2,
        read_only=True
    )
    service_id = serializers.PrimaryKeyRelatedField(
        source='service',
        queryset=Service.objects.all()
    )

    class Meta:
        model = BookingService
        fields = [
            'id', 'service_id', 'service_name', 'service_price',
            'quantity', 'price_at_booking', 'created_at'
        ]
        read_only_fields = ['id', 'created_at', 'price_at_booking']


class BookingSerializer(serializers.ModelSerializer):
    """Сериализатор для бронирования"""
    guests = BookingGuestInputSerializer(
        many=True, write_only=True, required=True,
        help_text='Список гостей. Первый — основной (обязателен guest_id). Остальные — взрослый с '
                   'профилем (guest_id), ребёнок (child_age), либо "безымянный" слот — пустой элемент '
                   'без обоих полей: он засчитывается в guests_count и в цену/occupancy как взрослый, '
                   'но без отдельного BookingGuest — данные для него заводятся позже через add_guest '
                   '(см. guest_registration_status/guests_need_reconciliation). use_child_pricing '
                   'тарифа влияет только на то, начисляется ли отдельная детская цена (иначе ребёнок '
                   'тарифицируется как обычный гость).'
    )
    additional_service_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Service.objects.none()),
        write_only=True, required=False, default=list,
        help_text='Доп. платные услуги юнита, не входящие в тариф — стоимость каждой умножается '
                   'на кол-во суток брони и добавляется к total_price. Бесплатные услуги юнита и '
                   'услуги, входящие в тариф, подключаются автоматически и здесь указывать не нужно.'
    )
    payment_type = serializers.ChoiceField(
        choices=BOOKING_PAYMENT_TYPE_CHOICES, required=False, default=None, allow_null=True,
        write_only=True,
        help_text='Только для ручных броней (is_manual=True) — как записать оплату при создании: '
                   'по гарантии тарифа (deposit, требует rate_plan.guarantee_type=prepayment) или '
                   'сразу целиком (full). Не передано (или null) — бронь стартует без платежа '
                   '(вся сумма в amount_due), как обычно; оплата фиксируется отдельно через '
                   'POST /bookings/{id}/record_manual_payment/. Передавать имеет смысл только когда '
                   'оплата владельцу уже фактически получена в момент создания брони.'
    )
    paid_amount = serializers.SerializerMethodField(
        help_text='Сколько оплачено владельцу напрямую (payment_type=manual, Payment.status=paid). '
                   'Сервисный сбор сюда не входит — см. service_fee_paid_amount отдельно.'
    )
    amount_due = serializers.SerializerMethodField(
        help_text='Остаток к оплате — total_price минус paid_amount И service_fee_paid_amount вместе'
    )
    service_fee_paid_amount = serializers.SerializerMethodField(
        help_text='Оплаченный сервисный сбор (payment_type=service_fee) — отдельно от paid_amount '
                   '(который строго про manual-платежи владельцу напрямую). Тоже часть total_price и '
                   'учитывается при расчёте amount_due, просто на фронте показывается отдельной строкой.'
    )
    overpaid_amount = serializers.SerializerMethodField(
        help_text='Переплата (paid_amount минус total_price, если > 0) — например, после уменьшения '
                   'цены при редактировании брони (сняли гостя/услугу, сократили даты). Только для '
                   'отображения — возврат гостю не выполняется автоматически.'
    )
    guarantee_notice = serializers.SerializerMethodField(
        help_text='null — гарантия тарифом не настроена. {"required": true, "amount": "..."} — эту сумму '
                   'нужно лично собрать с гостя при подтверждении брони (через сервис не проходит вовсе).'
    )
    manual_refunded_amount = serializers.SerializerMethodField(
        help_text='Сколько владелец уже отметил как возвращённое гостю напрямую '
                   '(POST /bookings/{id}/record_manual_refund/) — бухгалтерская пометка, не движение денег.'
    )

    channel_name = serializers.SerializerMethodField(
        help_text='Название канала продаж (SalesChannel.name), через который создана бронь — только для '
                   'source=channel и только если у подключения (channel_connection) ещё не удалён сам канал. '
                   'null для остальных источников.'
    )

    unit_data = serializers.SerializerMethodField()
    booking_guests = BookingGuestSerializer(many=True, read_only=True)
    booking_services = BookingServiceSerializer(many=True, read_only=True)

    # 👇 Добавляем поле для основного гостя (для чтения)
    main_guest = serializers.SerializerMethodField()
    guest_registration_status = serializers.SerializerMethodField(
        help_text='Полнота состава гостей брони (для передачи данных в МВД — по всем гостям, не только '
                   'иностранным) — сколько гостей ожидается по guests_count, сколько заведено фактически '
                   '(booking_guests) и у скольки из заведённых именных гостей не заполнены все нужные '
                   'поля (см. Guest.REGISTRATION_REQUIRED_FIELDS).'
    )
    guests_need_reconciliation = serializers.SerializerMethodField(
        help_text='Нужна ли сверка состава гостей — True, если число заведённых booking_guests не '
                   'совпадает с guests_count, либо guest_registration_status.ready_for_registration '
                   'ложно (не хватает гостей или документов). Та же логика, что и в '
                   'bookings.utils.get_occupancy_by_unit (используется в /bookings/occupancy/ и в '
                   'шахматке тарифа), сведённая для одной конкретной брони.'
    )

    class Meta:
        model = Booking
        fields = [
            'id', 'booking_number', 'unit', 'unit_data', 'rate_plan',
            'guests', 'additional_service_ids', 'payment_type',
            'check_in', 'check_out', 'guests_count',
            'is_manual', 'price_adjustment_type', 'price_adjustment_value', 'total_price',
            'source', 'status', 'cancellation_reason', 'cancellation_comment', 'cancellation_requested_at', 'comment',
            'auto_send_guest_emails',
            'requested_early_checkin', 'early_checkin_hours', 'early_checkin_fee',
            'requested_late_checkout', 'late_checkout_hours', 'late_checkout_fee',
            'actual_check_in_at', 'actual_check_out_at',
            'paid_amount', 'amount_due', 'overpaid_amount', 'manual_refunded_amount',
            'service_fee_paid_amount', 'owner_settlement_amount_at_cancellation',
            'manual_refund_amount_at_cancellation', 'currency', 'guarantee_notice', 'widget',
            'channel_connection', 'channel_name',
            'booking_guests', 'booking_services',
            'main_guest', 'guest_registration_status', 'guests_need_reconciliation',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'booking_number', 'source', 'cancellation_reason', 'cancellation_comment',
            'cancellation_requested_at', 'owner_settlement_amount_at_cancellation',
            'manual_refund_amount_at_cancellation', 'main_guest',
            'guest_registration_status', 'guests_need_reconciliation', 'widget', 'channel_connection', 'channel_name',
            'created_at', 'updated_at'
        ]
        extra_kwargs = {
            # total_price обычно считается автоматически по выбранному
            # rate_plan — но для ручных броней (is_manual=True) без тарифа
            # его можно и нужно указать явно, т.к. цена не обязана
            # совпадать ни с одним тарифом.
            'total_price': {'required': False},
            # Обязателен для обычной брони, необязателен для ручной —
            # проверяется в validate().
            'rate_plan': {'required': False},
            # Всегда считаются автоматически по правилам тарифа — ввести
            # вручную нельзя (тариф сам определяет фикс/процент/почасовую доплату).
            'early_checkin_fee': {'read_only': True},
            'late_checkout_fee': {'read_only': True},
            # Проставляются только через POST /bookings/{id}/check_in|check_out/.
            'actual_check_in_at': {'read_only': True},
            'actual_check_out_at': {'read_only': True},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        # Гостя можно привязать к брони, только если он "ваш" (создан вами) —
        # иначе можно было бы подставить чужой guest_id, зная его id.
        # То же самое для unit — иначе можно было бы забронировать чужую
        # единицу, просто зная её id. Менеджер работает с данными владельца,
        # поэтому сравниваем через effective_owner, а не request.user напрямую.
        # (request.user.is_authenticated исключает анонимного пользователя,
        # в т.ч. фейковый запрос при генерации OpenAPI-схемы.)
        if request and request.user.is_authenticated:
            from django.db.models import Q
            from units.models import Unit
            from rateplans.models import RatePlan
            from core.permissions import get_effective_owner
            user = request.user
            owner = get_effective_owner(request)
            self.fields['guests'].child.fields['guest_id'].queryset = Guest.objects.filter(created_by=owner)
            self.fields['unit'].queryset = Unit.objects.filter(
                Q(hotel__user=owner) | Q(owner=owner), is_active=True
            )
            rate_plan_queryset = RatePlan.objects.filter(owner=owner, is_active=True)
            if user.role == 'manager':
                # Владелец может ограничить конкретному менеджеру список
                # тарифов, доступных при ручном создании брони (restrict_to_managers).
                rate_plan_queryset = rate_plan_queryset.filter(
                    Q(restrict_to_managers=False) | Q(allowed_managers=user)
                )
            self.fields['rate_plan'].queryset = rate_plan_queryset
            self.fields['additional_service_ids'].child.queryset = Service.objects.filter(user=owner)

    @extend_schema_field(GuestSerializer(allow_null=True))
    def get_main_guest(self, obj):
        """Получить основного гостя"""
        main = obj.booking_guests.filter(is_main=True).first()
        if main:
            return GuestSerializer(main.guest).data
        return None

    @extend_schema_field({'type': 'string', 'nullable': True})
    def get_channel_name(self, obj):
        if obj.channel_connection_id:
            return obj.channel_connection.channel.name
        return None

    @extend_schema_field({
        'type': 'object',
        'properties': {
            'expected_guests': {'type': 'integer'},
            'registered_guests': {'type': 'integer'},
            'missing_guests': {'type': 'integer'},
            'guests_without_documents': {'type': 'integer'},
            'ready_for_registration': {'type': 'boolean'},
        },
    })
    def get_guest_registration_status(self, obj):
        """
        Не блокирует ни одно действие (check_in/confirm/cancel) — только
        информирует. missing_guests>0 — не хватает мест (booking_guests
        меньше guests_count); guests_without_documents — среди уже заведённых
        ИМЕННЫХ гостей (guest_id задан) сколько не готовы к передаче в МВД,
        см. Guest.is_registration_data_complete()/REGISTRATION_REQUIRED_FIELDS
        (не только document_type/document_number — вся форма, единая для
        всех гостей, не только иностранных). Гость-ребёнок без профиля
        (guest=None, только child_age) в этот счётчик не попадает — у него
        просто нет Guest, чтобы туда что-то положить.
        """
        booking_guests = list(obj.booking_guests.all())
        registered = len(booking_guests)
        expected = obj.guests_count
        named_guests = [bg.guest for bg in booking_guests if bg.guest_id]
        guests_without_documents = sum(
            1 for guest in named_guests if not guest.is_registration_data_complete()
        )
        missing_guests = max(expected - registered, 0)
        return {
            'expected_guests': expected,
            'registered_guests': registered,
            'missing_guests': missing_guests,
            'guests_without_documents': guests_without_documents,
            'ready_for_registration': missing_guests == 0 and guests_without_documents == 0,
        }

    def get_guests_need_reconciliation(self, obj) -> bool:
        """
        Сведение guest_registration_status в один флаг — плюс отдельно ловит
        случай registered_guests > guests_count (missing_guests в
        guest_registration_status капается по 0 и такое не покажет, а
        ready_for_registration в этом случае был бы True). Та же формула,
        что и bookings.utils.get_occupancy_by_unit — там она же батчится на
        много броней сразу для дашборда/шахматки, здесь — для одной брони.
        """
        status = self.get_guest_registration_status(obj)
        return status['registered_guests'] != obj.guests_count or not status['ready_for_registration']

    def get_paid_amount(self, obj) -> str:
        return str(obj.get_paid_amount())

    def get_amount_due(self, obj) -> str:
        return str(obj.get_amount_due())

    def get_service_fee_paid_amount(self, obj) -> str:
        return str(obj.get_service_fee_paid_amount())

    def get_overpaid_amount(self, obj) -> str:
        return str(obj.get_overpaid_amount())

    def get_manual_refunded_amount(self, obj) -> str:
        return str(obj.get_manual_refunded_amount())

    @extend_schema_field({
        'type': 'object', 'nullable': True,
        'properties': {'required': {'type': 'boolean'}, 'amount': {'type': 'string'}},
    })
    def get_guarantee_notice(self, obj):
        from .utils import get_booking_guarantee_notice
        return get_booking_guarantee_notice(obj)

    @extend_schema_field(inline_serializer('BookingUnitData', {
        'id': serializers.IntegerField(),
        'name': serializers.CharField(),
        'city': serializers.CharField(allow_null=True),
        'hotel': inline_serializer('BookingUnitDataHotel', {
            'id': serializers.IntegerField(),
            'name': serializers.CharField(),
            'check_in_time': serializers.CharField(),
            'check_out_time': serializers.CharField(),
        }, allow_null=True),
    }))
    def get_unit_data(self, obj):
        """
        Данные бронируемой единицы, включая check_in_time/check_out_time
        отеля (с учётом Hotel.get_effective()) — чтобы попап брони не делал
        отдельный запрос /hotels/{id}/ только за этими двумя полями.
        """
        if not obj.unit:
            return None
        return {
            'id': obj.unit.id,
            'name': obj.unit.name,
            'hotel': {
                'id': obj.unit.hotel.id,
                'name': obj.unit.hotel.name,
                'check_in_time': obj.unit.hotel.get_effective('check_in_time'),
                'check_out_time': obj.unit.hotel.get_effective('check_out_time'),
            } if obj.unit.hotel_id else None,
            'city': obj.unit.get_effective('city'),
        }

    def validate(self, data):
        """Проверка перед созданием/обновлением бронирования"""
        # При partial update (например resize брони через PATCH только
        # {check_in, check_out}, без unit/rate_plan) DRF не кладёт
        # непереданные поля в data вовсе — .get('unit')/.get('rate_plan')
        # молча дают None, и весь блок проверок ниже (пересечение с другими
        # бронями, мин. срок, покрытие ценой, is_checkin_allowed, окно
        # продаж), завязанный на unit/rate_plan, тихо пропускался бы, как
        # будто у брони вообще нет ни единицы, ни тарифа. Явный null в
        # payload по-прежнему уважается — fallback срабатывает только когда
        # ключ отсутствует вовсе (unit не бывает null, но для единообразия
        # с rate_plan используется тот же .get(key, fallback) паттерн).
        unit = data.get('unit', getattr(self.instance, 'unit', None))
        rate_plan = data.get('rate_plan', getattr(self.instance, 'rate_plan', None))
        guests = data.get('guests', [])
        # Тот же fallback, что и для unit/rate_plan выше — иначе partial PATCH
        # только одним из двух полей (например, перетягивание края брони в
        # шахматке дашборда — {check_in} ИЛИ {check_out} по отдельности)
        # оставляет второе None, и весь блок проверок ниже (пересечение с
        # другими бронями, мин. срок, is_checkin_allowed, окно продаж,
        # find_unavailable_dates), завязанный на "check_in and check_out",
        # тихо пропускается — бронь можно растянуть поверх соседней.
        check_in = data.get('check_in', getattr(self.instance, 'check_in', None))
        check_out = data.get('check_out', getattr(self.instance, 'check_out', None))

        # Проверка: указаны гости (только при создании — partial update может
        # не трогать состав гостей вовсе, например PATCH одного comment)
        if self.instance is None and not guests:
            raise serializers.ValidationError(
                _('Необходимо указать хотя бы одного гостя (guests)')
            )
        if guests:
            if not guests[0].get('guest_id'):
                raise serializers.ValidationError(
                    {'guests': _('Первый гость — основной, для него обязателен guest_id')}
                )
            main_guest = guests[0]['guest_id']
            if not main_guest.email or not main_guest.phone:
                raise serializers.ValidationError(
                    {'guests': _('У основного (контактного) гостя должны быть заполнены email и телефон')}
                )
            # Остальные (не основной) гости — взрослый с профилем (guest_id),
            # ребёнок (child_age), либо "безымянный" слот (ни того, ни
            # другого) — он допустим и намеренно НЕ создаёт BookingGuest (см.
            # create() ниже), только учитывается в guests_count/occupancy/цене
            # как взрослый. Раньше такой слот проходил эту валидацию точно
            # так же, но падал в BookingGuest.clean() УЖЕ ПОСЛЕ создания
            # брони — бронь оставалась в БД с ценой/guests_count на N гостей,
            # но частью не заведённых booking_guests.
            children = [g['child_age'] for g in guests if g.get('child_age') is not None]
            if children:
                if unit:
                    from .utils import get_max_child_age
                    max_age = get_max_child_age(unit)
                    invalid_ages = [age for age in children if not (0 <= age <= max_age)]
                    if invalid_ages:
                        raise serializers.ValidationError({
                            'guests': _('Возраст ребёнка должен быть от 0 до %(max_age)s лет: %(ages)s') % {
                                'max_age': max_age, 'ages': invalid_ages,
                            }
                        })
            if unit and self.instance is None:
                from .utils import validate_occupancy
                validate_occupancy(unit, adults_count=len(guests) - len(children), children_count=len(children))

        # Проверка: дата выезда позже даты заезда
        if check_in and check_out and check_in >= check_out:
            raise serializers.ValidationError(
                _('Дата выезда должна быть позже даты заезда')
            )

        # Проверка: количество гостей
        if data.get('guests_count', 1) < 1:
            raise serializers.ValidationError(
                _('Количество гостей должно быть не менее 1')
            )

        is_manual = data.get('is_manual', getattr(self.instance, 'is_manual', False))

        # payment_type=deposit только для ручных броней с настроенной у
        # тарифа гарантией — для обычной/виджет-брони способ оплаты
        # выбирается отдельно, уже после создания (см. payments.services).
        # Не передано вовсе (None) — бронь просто стартует без платежа,
        # проверка ниже не нужна.
        payment_type = data.get('payment_type')
        if payment_type == 'deposit':
            if not is_manual:
                raise serializers.ValidationError(
                    {'payment_type': _('Выбор способа оплаты доступен только для ручных броней')}
                )
            if not (rate_plan and rate_plan.guarantee_type == 'prepayment'):
                raise serializers.ValidationError({
                    'payment_type': _('У выбранного тарифа не настроена предоплата — доступна только полная оплата')
                })

        if not is_manual:
            if self.instance is None and not rate_plan:
                raise serializers.ValidationError(
                    {'rate_plan': _('Для обычной брони нужно выбрать тарифный план')}
                )
            # Только при создании — на update price_adjustment_* всё равно
            # игнорируется (см. update() ниже), поэтому и проверять на этом
            # этапе нечего.
            if self.instance is None and data.get('price_adjustment_value'):
                raise serializers.ValidationError(
                    {'price_adjustment_value': _('Наценка/скидка доступна только для ручных броней')}
                )

        # Перенос уже существующей брони на другой юнит (drag-and-drop брони
        # целиком в шахматке дашборда — {unit} с теми же или новыми датами)
        # — вместимость нового юнита проверяется здесь, а не только при
        # создании (см. validate_occupancy ниже под `if guests:`, которая
        # запускается только когда self.instance is None). Состав гостей на
        # update берётся из уже сохранённых booking_guests, а не из data
        # ['guests'] — список гостей при переносе юнита обычно не передаётся.
        if self.instance is not None and 'unit' in data and unit and unit != self.instance.unit:
            from .utils import validate_occupancy
            existing_guests = list(self.instance.booking_guests.all())
            children_count = sum(1 for bg in existing_guests if bg.child_age is not None)
            validate_occupancy(
                unit, adults_count=len(existing_guests) - children_count, children_count=children_count,
            )

        # Проверка: доступность единицы (актуально всегда, в т.ч. для ручных
        # броней — физически номер нельзя сдать дважды на одни даты)
        if unit and check_in and check_out and check_out > check_in:
            from .utils import is_available_for_dates, find_unavailable_dates, is_checkin_allowed

            if not is_available_for_dates(unit, check_in, check_out, self.instance):
                raise serializers.ValidationError(
                    _('"%(unit)s" занята на выбранные даты') % {'unit': unit.name}
                )

            # Бронь без цены (или явно закрытая через RatePlanRestriction.
            # sales_closed) на какой-то из дней недопустима — но это правило
            # ТАРИФА, а не свойство "ручная/не ручная" брони: любая бронь
            # (в т.ч. ручная — она может использовать rate_plan как базу для
            # наценки/скидки) с выбранным тарифом должна ему соответствовать
            # по минимуму ночей/границам гостей/окну продаж/покрытию ценой.
            # Без rate_plan — будь то ручная бронь изначально, или перенос
            # уже существующей не-ручной брони на юнит/даты, которые ни один
            # тариф не покрывает (explicit rate_plan=null, см. fallback
            # выше) — проверять нечего, цена в обоих случаях своя, вне тарифа.
            if rate_plan:
                nights = (check_out - check_in).days
                min_nights = rate_plan.get_effective_min_nights()
                if nights < min_nights:
                    raise serializers.ValidationError(
                        _('Тариф «%(name)s» требует минимум %(min_nights)s ноч(ей)') % {
                            'name': rate_plan.name, 'min_nights': min_nights,
                        }
                    )
                if guests and not rate_plan.accepts_guests_count(len(guests)):
                    bounds = _('от %(min)s') % {'min': rate_plan.min_guests}
                    if rate_plan.max_guests:
                        bounds += _(' до %(max)s') % {'max': rate_plan.max_guests}
                    raise serializers.ValidationError(
                        _('Тариф «%(name)s» применяется только при количестве гостей %(bounds)s') % {
                            'name': rate_plan.name, 'bounds': bounds,
                        }
                    )
                if not is_checkin_allowed(rate_plan, unit, check_in):
                    raise serializers.ValidationError(
                        _('Заезд %(date)s закрыт для тарифа «%(name)s»') % {
                            'date': check_in.isoformat(), 'name': rate_plan.name,
                        }
                    )
                if not rate_plan.is_within_release_window(check_in):
                    raise serializers.ValidationError(
                        _('Тариф «%(name)s» сейчас не открыт для продажи на заезд %(date)s') % {
                            'name': rate_plan.name, 'date': check_in.isoformat(),
                        }
                    )
                unavailable = find_unavailable_dates(rate_plan, unit, check_in, check_out)
                if unavailable:
                    preview = ', '.join(d.isoformat() for d in unavailable[:5])
                    suffix = '...' if len(unavailable) > 5 else ''
                    raise serializers.ValidationError(
                        _('"%(unit)s" не продаётся по тарифу «%(name)s» на выбранные даты '
                          '(недоступны: %(preview)s%(suffix)s)') % {
                            'unit': unit.name, 'name': rate_plan.name,
                            'preview': preview, 'suffix': suffix,
                        }
                    )

        if is_manual and self.instance is None and not rate_plan and not data.get('total_price'):
            raise serializers.ValidationError(
                {'total_price': _('Для ручной брони без тарифа нужно указать итоговую цену явно')}
            )

        # total_price не может стать меньше уже оплаченного сервисного сбора
        # (payment_type=service_fee) — это деньги, реально прошедшие через
        # платформу, а не вычитаемые из total_price (см. Booking.get_paid_amount).
        # Проверяем только явную установку total_price владельцем — авто-пересчёт
        # в update() ниже сам подстраховывается тем же порогом.
        if self.instance is not None and 'total_price' in data:
            from django.db.models import Sum
            service_fee_paid = self.instance.payments.filter(
                status='paid', payment_type='service_fee'
            ).aggregate(s=Sum('amount'))['s'] or Decimal('0')
            if data['total_price'] < service_fee_paid:
                raise serializers.ValidationError({
                    'total_price': _(
                        'Итоговая сумма не может быть меньше уже оплаченного сервисного сбора (%(fee)s)'
                    ) % {'fee': service_fee_paid}
                })

        # Ранний заезд/поздний выезд — доплата считается по правилам
        # выбранного тарифа, поэтому без тарифа запрос не имеет смысла.
        requested_early_checkin = data.get(
            'requested_early_checkin', getattr(self.instance, 'requested_early_checkin', False)
        )
        requested_late_checkout = data.get(
            'requested_late_checkout', getattr(self.instance, 'requested_late_checkout', False)
        )
        if (requested_early_checkin or requested_late_checkout) and not rate_plan:
            raise serializers.ValidationError({
                'rate_plan': _('Ранний заезд/поздний выезд доступны только при выбранном тарифном плане')
            })
        if requested_early_checkin and rate_plan:
            if rate_plan.early_checkin_mode == 'hourly' and not data.get('early_checkin_hours'):
                raise serializers.ValidationError({
                    'early_checkin_hours': _('Тариф «%(name)s» требует указать количество часов') % {
                        'name': rate_plan.name,
                    }
                })
            if check_in and unit:
                from .utils import is_early_checkin_allowed
                if not is_early_checkin_allowed(rate_plan, unit, check_in, exclude_booking=self.instance):
                    raise serializers.ValidationError({
                        'requested_early_checkin': _(
                            'Ранний заезд недоступен на эту дату — тариф не разрешает его для этого '
                            'периода, либо в этот день выезжает другой гость'
                        )
                    })
        if requested_late_checkout and rate_plan:
            if rate_plan.late_checkout_mode == 'hourly' and not data.get('late_checkout_hours'):
                raise serializers.ValidationError({
                    'late_checkout_hours': _('Тариф «%(name)s» требует указать количество часов') % {
                        'name': rate_plan.name,
                    }
                })
            if check_out and unit:
                from .utils import is_late_checkout_allowed
                if not is_late_checkout_allowed(rate_plan, unit, check_out, exclude_booking=self.instance):
                    raise serializers.ValidationError({
                        'requested_late_checkout': _(
                            'Поздний выезд недоступен на эту дату — тариф не разрешает его для этого '
                            'периода, либо в этот день заезжает другой гость'
                        )
                    })

        # Доп. услуги — должны быть эффективно подключены к юниту напрямую
        # или через категорию (иначе физически недоступны для этой единицы,
        # независимо от тарифа) — см. services.utils.get_effective_unit_services.
        additional_services = data.get('additional_service_ids') or []
        if additional_services and unit:
            from services.utils import get_effective_unit_services
            connected_ids = {
                sid for sid, entry in get_effective_unit_services(unit).items() if entry['is_available']
            }
            invalid = [s.id for s in additional_services if s.id not in connected_ids]
            if invalid:
                raise serializers.ValidationError({
                    'additional_service_ids': _('Услуги %(ids)s не подключены к этой единице') % {'ids': invalid}
                })

        return data

    def create(self, validated_data):
        """Создание бронирования с автоматическим расчётом цены"""
        from decimal import Decimal
        from .utils import calculate_price_with_adjustment

        # Извлекаем guests/additional_service_ids/payment_type — не поля модели
        validated_data.pop('payment_type', None)
        guests = validated_data.pop('guests', [])
        additional_services = validated_data.pop('additional_service_ids', [])
        children_ages = [g['child_age'] for g in guests if g.get('child_age') is not None]
        adults_count = len(guests) - len(children_ages)

        # guests_count всегда выводится из реального списка guests, а не из
        # отдельно переданного числа — иначе оно могло бы разойтись с
        # фактическим составом гостей (что уже проверен в validate() через
        # validate_occupancy) и дать ложный отказ на грубой проверке в
        # Booking.clean() (там источник истины — guests_count, т.к. список
        # гостей туда ещё не попал).
        if guests:
            validated_data['guests_count'] = len(guests)

        unit = validated_data.get('unit')
        rate_plan = validated_data.get('rate_plan')
        price_adjustment_type = validated_data.get('price_adjustment_type') or 'percent'
        price_adjustment_value = validated_data.get('price_adjustment_value') or 0

        # awaiting_payment (ожидание сервисного сбора через провайдера) —
        # статус только для броней с публичного виджета (см.
        # WidgetBookingCreateSerializer.create()), где гость платит сам.
        # Бронь, создаваемая владельцем/менеджером здесь, никогда не ждёт
        # платёж через провайдер (оплата проживания — всегда напрямую между
        # гостем и владельцем, вне сервиса) — стартует сразу как "ожидает
        # подтверждения" (дефолтный status='pending' модели), явно
        # переданный status в payload (например сид-скрипт) не трогаем.

        # Рассчитываем цену — только если не задана явно. Обычная бронь
        # всегда считается по rate_plan; ручная бронь с выбранным rate_plan —
        # базовая цена по нему с применением наценки/скидки (процент или
        # фикс, положительное — скидка, отрицательное — наценка); ручная
        # бронь без rate_plan приходит со своей ценой, указанной явно в total_price.
        if unit and rate_plan and not validated_data.get('total_price'):
            validated_data['total_price'] = calculate_price_with_adjustment(
                rate_plan, unit, validated_data['check_in'], validated_data['check_out'],
                adults_count=adults_count or 1, child_ages=children_ages,
                # is_manual сам по себе тут не проверяется — validate() уже
                # не пропустит price_adjustment_value для не-ручной брони при
                # создании, так что к этому моменту оно осмысленно только
                # когда действительно применимо.
                price_adjustment_type=price_adjustment_type, price_adjustment_value=price_adjustment_value,
            )

        # Доплата за ранний заезд/поздний выезд — по правилам тарифа, поверх
        # стоимости проживания (полностью определяется тарифом — процент,
        # фикс. сумма или почасовая доплата с введёнными часами).
        extra_fees = Decimal('0')
        if rate_plan and validated_data.get('requested_early_checkin'):
            fee = rate_plan.calculate_early_checkin_fee(
                unit, validated_data['check_in'], hours=validated_data.get('early_checkin_hours'),
            )
            validated_data['early_checkin_fee'] = fee
            extra_fees += fee
        if rate_plan and validated_data.get('requested_late_checkout'):
            fee = rate_plan.calculate_late_checkout_fee(
                unit, validated_data['check_out'], hours=validated_data.get('late_checkout_hours'),
            )
            validated_data['late_checkout_fee'] = fee
            extra_fees += fee
        if extra_fees:
            validated_data['total_price'] = (validated_data.get('total_price') or Decimal('0')) + extra_fees

        # Создаём бронирование
        booking = super().create(validated_data)

        # Добавляем гостей — первый всегда основной (guest_id обязателен,
        # проверено в validate()), остальные — взрослые (guest_id) и/или
        # дети (child_age, надбавка начисляется сразу при создании слота).
        # "Безымянный" слот (ни guest_id, ни child_age — например, доп.
        # взрослый, для которого владелец ещё не завёл профиль) пропускается
        # здесь намеренно: он уже учтён в guests_count/adults_count выше, но
        # BookingGuest для него не создаётся, пока данные не появятся (см.
        # add_guest) — как и лишние взрослые в брони с виджета.
        for i, guest_data in enumerate(guests):
            if i > 0 and guest_data.get('guest_id') is None and guest_data.get('child_age') is None:
                continue
            BookingGuest.objects.create(
                booking=booking,
                guest=guest_data.get('guest_id'),
                is_main=(i == 0),
                child_age=guest_data.get('child_age'),
            )

        # Услуги: сперва бесплатные/входящие в тариф (без доплаты), затем
        # выбранные гостем платные допы (увеличивают total_price) — порядок
        # важен, чтобы допы не задваивались с уже включёнными.
        from services.utils import attach_included_and_free_services, attach_additional_services
        attach_included_and_free_services(booking)
        if additional_services:
            attach_additional_services(booking, additional_services)

        return booking

    # Поля, влияющие на итоговую цену — при их изменении на PATCH нужно
    # пересчитать total_price (см. update() ниже). guests_count сюда
    # намеренно не входит: состав гостей (и его надбавки) меняется только
    # через add_guest/remove_guest, отдельное число guests_count само по
    # себе цену не двигает. price_adjustment_type/value тоже намеренно не
    # входит — это инструмент только для создания брони (см. update() ниже,
    # оба поля там просто отбрасываются).
    PRICE_RELEVANT_FIELDS = frozenset({
        'check_in', 'check_out', 'rate_plan', 'unit',
        'requested_early_checkin', 'early_checkin_hours',
        'requested_late_checkout', 'late_checkout_hours',
    })

    def update(self, instance, validated_data):
        """
        Обновление брони — resize дат, смена тарифа, наценки/скидки и т.п.
        total_price пересчитывается автоматически, только если:
        - задет хотя бы одно из PRICE_RELEVANT_FIELDS выше, И
        - total_price не передан в этом же запросе явно — явная передача
          total_price всегда в приоритете (та же конвенция, что и в create():
          "рассчитываем цену, только если не задана явно"). Это и есть штатный
          способ провести бесплатное продление/изменение — владелец просто
          присылает текущий (или любой свой) total_price вместе с остальными
          полями, и автопересчёт не срабатывает.

        Без rate_plan (ручная бронь без тарифа, цена целиком произвольная)
        пересчитывать нечего — total_price остаётся тем, что прислали (или
        не меняется, если total_price не передан).

        Доп. услуги (booking_services) пересчётом не затрагиваются — их
        стоимость меняется только через add_service/remove_service
        (bookings.views.BookingViewSet), здесь их текущая сумма просто
        добавляется поверх заново посчитанной цены проживания.

        total_price никогда не пересчитывается ниже уже оплаченного
        сервисного сбора (Payment.payment_type=service_fee) — он часть
        total_price, а не вычитается из неё (см. Payment._process_booking_service_fee/
        Booking.get_paid_amount), так что resize/смена тарифа после оплаты
        сбора не может молча увести total_price в состояние, будто гость
        должен меньше, чем уже фактически прошло через платформу.
        """
        from decimal import Decimal
        from .utils import compute_recalculated_total_price

        validated_data.pop('payment_type', None)
        validated_data.pop('guests', None)
        validated_data.pop('additional_service_ids', None)
        # status меняется только через выделенные действия (confirm/cancel/
        # check_in/check_out) — те содержат нужную бизнес-логику (расчёт
        # возврата, owner_settlement_amount_at_cancellation, уведомления,
        # проверки состояния). Прямой PATCH {"status": ...} раньше тихо
        # менял статус в обход всего этого — молча игнорируем, как и
        # остальные виртуальные/защищённые поля выше (см. security-аудит
        # 2026-08-11). При создании (create(), ниже) status по-прежнему
        # можно передать явно — там нет предыдущего состояния, которое
        # можно было бы обойти.
        validated_data.pop('status', None)
        # is_manual решается один раз в момент создания — кто заводит бронь
        # (владелец/сотрудник через дашборд — True, гость сам через виджет —
        # False, пока это единственный self-service канал) — и дальше не
        # должен меняться прямым PATCH: от него зависит, какие проверки
        # вообще применяются к брони (обязательность rate_plan, наценка/
        # скидка, payment_type=deposit и т.д., см. validate() выше) — молча
        # перекрашивать уже существующую бронь в другой режим валидации
        # задним числом не должно быть возможно. При создании (create(),
        # ниже) по-прежнему передаётся явно.
        validated_data.pop('is_manual', None)
        # price_adjustment_type/value — инструмент только для создания брони
        # (наценка/скидка от цены тарифа в моменте, когда владелец вручную
        # заводит бронь). На update ничего не пересчитывает и не должно —
        # см. compute_recalculated_total_price(), которая больше не знает
        # об этих полях — молча игнорируем, как и остальные поля выше.
        validated_data.pop('price_adjustment_type', None)
        validated_data.pop('price_adjustment_value', None)

        should_recalculate = (
            'total_price' not in validated_data
            and self.PRICE_RELEVANT_FIELDS & set(validated_data.keys())
        )

        booking = super().update(instance, validated_data)

        if should_recalculate and booking.rate_plan_id:
            rate_plan = booking.rate_plan
            booking.total_price = compute_recalculated_total_price(
                booking, rate_plan, booking.unit, booking.check_in, booking.check_out,
            )
            booking.early_checkin_fee = (
                rate_plan.calculate_early_checkin_fee(
                    booking.unit, booking.check_in, hours=booking.early_checkin_hours,
                ) if booking.requested_early_checkin else Decimal('0')
            )
            booking.late_checkout_fee = (
                rate_plan.calculate_late_checkout_fee(
                    booking.unit, booking.check_out, hours=booking.late_checkout_hours,
                ) if booking.requested_late_checkout else Decimal('0')
            )
            booking.save(update_fields=['total_price', 'early_checkin_fee', 'late_checkout_fee'])

        return booking


class RecordManualPaymentSerializer(serializers.Serializer):
    """Тело запроса для BookingViewSet.record_manual_payment — см. payments.services.record_additional_manual_payment."""
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0.01'),
        help_text='Сумма доплаты. Если не указана — вся текущая amount_due.'
    )


class CancelBookingSerializer(serializers.Serializer):
    """Тело запроса для BookingViewSet.cancel — см. bookings.services.cancel_booking."""
    comment = serializers.CharField(
        required=False, allow_blank=True,
        help_text='Необязательный комментарий владельца/менеджера — почему бронь отменена '
                   '(например «создана по ошибке»). Сохраняется в Booking.cancellation_comment, '
                   'чисто для истории — ни на что не влияет.'
    )


class RecordManualRefundSerializer(serializers.Serializer):
    """Тело запроса для BookingViewSet.record_manual_refund — см. bookings.services.record_manual_refund."""
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0'),
        help_text='Сумма возврата гостю. Если не указана — расчёт по правилам аннуляции тарифа '
                   '(как в cancellation_preview.owner_settlement_amount). 0 — ничего не возвращать, '
                   'вся полученная сумма — простить штраф полностью, любое значение между.'
    )
    at_cancellation = serializers.BooleanField(
        required=False, default=False,
        help_text='Возврат оформляется именно в рамках аннуляции брони — снэпшотит amount в '
                   'Booking.manual_refund_amount_at_cancellation. Не передавайте для возврата вне отмены '
                   '(например отдельная кнопка «оформить возврат» на странице брони) — снэпшот аннуляции '
                   'останется нетронутым.'
    )