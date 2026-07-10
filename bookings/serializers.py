# bookings/serializers.py

from rest_framework import serializers
from .models import Guest, Booking, BookingGuest, BookingService
from services.models import Service


class GuestSerializer(serializers.ModelSerializer):
    """Сериализатор для гостя"""
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = Guest
        fields = [
            'id', 'first_name', 'last_name', 'full_name',
            'email', 'phone', 'passport_number', 'comment',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_full_name(self, obj) -> str:
        return obj.get_full_name()


class BookingGuestSerializer(serializers.ModelSerializer):
    """Сериализатор для гостя в бронировании"""
    guest_data = GuestSerializer(source='guest', read_only=True)
    guest_id = serializers.PrimaryKeyRelatedField(
        source='guest',
        queryset=Guest.objects.all(),
        write_only=True
    )

    class Meta:
        model = BookingGuest
        fields = ['id', 'guest_id', 'guest_data', 'is_main']
        read_only_fields = ['id']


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
        queryset=Service.objects.all(),
        write_only=True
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
    guest_data = GuestSerializer(source='guest', read_only=True)

    # 👇 Убираем guest и guest_id, оставляем только guest_ids
    guest_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Guest.objects.all()),
        write_only=True,
        required=True,
        help_text="Список ID гостей. Первый будет основным."
    )
    additional_service_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=Service.objects.none()),
        write_only=True, required=False, default=list,
        help_text='Доп. платные услуги юнита, не входящие в тариф — стоимость каждой умножается '
                   'на кол-во суток брони и добавляется к total_price. Бесплатные услуги юнита и '
                   'услуги, входящие в тариф, подключаются автоматически и здесь указывать не нужно.'
    )

    unit_data = serializers.SerializerMethodField()
    booking_guests = BookingGuestSerializer(many=True, read_only=True)
    booking_services = BookingServiceSerializer(many=True, read_only=True)

    # 👇 Добавляем поле для основного гостя (для чтения)
    main_guest = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            'id', 'unit', 'unit_data', 'rate_plan',
            'guest_ids', 'additional_service_ids',
            'check_in', 'check_out', 'guests_count',
            'is_manual', 'discount_percent', 'total_price', 'status', 'comment',
            'requested_early_checkin', 'early_checkin_hours', 'early_checkin_fee',
            'requested_late_checkout', 'late_checkout_hours', 'late_checkout_fee',
            'booking_guests', 'booking_services',
            'main_guest', 'guest_data',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'main_guest', 'guest_data',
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
            # Обычно считаются автоматически по правилам тарифа — писать
            # вручную нужно только при early/late_*_mode=manual (проверяется
            # в validate()).
            'early_checkin_fee': {'required': False},
            'late_checkout_fee': {'required': False},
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
        if request and request.user.is_authenticated and not request.user.is_superuser:
            from django.db.models import Q
            from units.models import Unit
            from rateplans.models import RatePlan
            owner = request.user.effective_owner
            self.fields['guest_ids'].child.queryset = Guest.objects.filter(created_by=owner)
            self.fields['unit'].queryset = Unit.objects.filter(
                Q(hotel__user=owner) | Q(owner=owner)
            )
            self.fields['rate_plan'].queryset = RatePlan.objects.filter(owner=owner)
            self.fields['additional_service_ids'].child.queryset = Service.objects.filter(user=owner)

    def get_main_guest(self, obj) -> dict | None:
        """Получить основного гостя"""
        main = obj.booking_guests.filter(is_main=True).first()
        if main:
            return GuestSerializer(main.guest).data
        return None

    def get_unit_data(self, obj) -> dict | None:
        """Получить данные бронируемой единицы"""
        if not obj.unit:
            return None
        return {
            'id': obj.unit.id,
            'name': obj.unit.name,
            'hotel': {
                'id': obj.unit.hotel.id,
                'name': obj.unit.hotel.name,
            } if obj.unit.hotel_id else None,
            'city': obj.unit.get_effective('city'),
        }

    def validate(self, data):
        """Проверка перед созданием/обновлением бронирования"""
        unit = data.get('unit')
        rate_plan = data.get('rate_plan')
        guest_ids = data.get('guest_ids', [])
        check_in = data.get('check_in')
        check_out = data.get('check_out')

        # Проверка: указаны гости (только при создании — partial update может
        # не трогать состав гостей вовсе, например PATCH одного comment)
        if self.instance is None and not guest_ids:
            raise serializers.ValidationError(
                'Необходимо указать хотя бы одного гостя (guest_ids)'
            )

        # Проверка: дата выезда позже даты заезда
        if check_in and check_out and check_in >= check_out:
            raise serializers.ValidationError(
                'Дата выезда должна быть позже даты заезда'
            )

        # Проверка: количество гостей
        if data.get('guests_count', 1) < 1:
            raise serializers.ValidationError(
                'Количество гостей должно быть не менее 1'
            )

        is_manual = data.get('is_manual', getattr(self.instance, 'is_manual', False))

        if not is_manual:
            if self.instance is None and not rate_plan:
                raise serializers.ValidationError(
                    {'rate_plan': 'Для обычной брони нужно выбрать тарифный план'}
                )
            if data.get('discount_percent'):
                raise serializers.ValidationError(
                    {'discount_percent': 'Скидка доступна только для ручных броней'}
                )

        # Проверка: доступность единицы (актуально всегда, в т.ч. для ручных
        # броней — физически номер нельзя сдать дважды на одни даты)
        if unit and check_in and check_out and check_out > check_in:
            from .utils import is_available_for_dates, find_unpriced_dates, is_checkin_allowed

            if not is_available_for_dates(unit, check_in, check_out, self.instance):
                raise serializers.ValidationError(
                    f'"{unit.name}" занята на выбранные даты'
                )

            # Бронь без цены на какой-то из дней недопустима — единица
            # должна явно продаваться по тарифу (иметь активный
            # RatePlanPeriod без sales_closed) на весь запрошенный период,
            # иначе оплата будет 0₽ за эти дни. Для ручных броней не
            # действует — там цена своя, вне тарифов.
            if not is_manual:
                nights = (check_out - check_in).days
                min_nights = rate_plan.get_effective_min_nights()
                if nights < min_nights:
                    raise serializers.ValidationError(
                        f'Тариф «{rate_plan.name}» требует минимум {min_nights} ноч(ей)'
                    )
                if not is_checkin_allowed(rate_plan, unit, check_in):
                    raise serializers.ValidationError(
                        f'Заезд {check_in.isoformat()} закрыт для тарифа «{rate_plan.name}»'
                    )
                if not rate_plan.is_within_release_window(check_in):
                    raise serializers.ValidationError(
                        f'Тариф «{rate_plan.name}» сейчас не открыт для продажи на заезд {check_in.isoformat()}'
                    )
                unpriced = find_unpriced_dates(rate_plan, unit, check_in, check_out)
                if unpriced:
                    preview = ', '.join(d.isoformat() for d in unpriced[:5])
                    suffix = '...' if len(unpriced) > 5 else ''
                    raise serializers.ValidationError(
                        f'"{unit.name}" не продаётся по тарифу «{rate_plan.name}» на выбранные '
                        f'даты (нет цены на: {preview}{suffix})'
                    )

        if is_manual and self.instance is None and not rate_plan and not data.get('total_price'):
            raise serializers.ValidationError(
                {'total_price': 'Для ручной брони без тарифа нужно указать итоговую цену явно'}
            )

        # Ранний заезд/поздний выезд — доплата считается по правилам
        # выбранного тарифа, поэтому без тарифа запрос не имеет смысла.
        requested_early_checkin = data.get(
            'requested_early_checkin', getattr(self.instance, 'requested_early_checkin', False)
        )
        requested_late_checkout = data.get(
            'requested_late_checkout', getattr(self.instance, 'requested_late_checkout', False)
        )
        if (requested_early_checkin or requested_late_checkout) and not rate_plan:
            raise serializers.ValidationError(
                {'rate_plan': 'Ранний заезд/поздний выезд доступны только при выбранном тарифном плане'}
            )
        if requested_early_checkin and rate_plan:
            if rate_plan.early_checkin_mode == 'manual' and not data.get('early_checkin_fee'):
                raise serializers.ValidationError(
                    {'early_checkin_fee': f'Тариф «{rate_plan.name}» требует указать стоимость раннего заезда вручную'}
                )
            if rate_plan.early_checkin_mode == 'hourly' and not data.get('early_checkin_hours'):
                raise serializers.ValidationError(
                    {'early_checkin_hours': f'Тариф «{rate_plan.name}» требует указать количество часов'}
                )
            if check_in and unit:
                from .utils import is_early_checkin_allowed
                if not is_early_checkin_allowed(rate_plan, unit, check_in, exclude_booking=self.instance):
                    raise serializers.ValidationError(
                        {'requested_early_checkin': 'Ранний заезд недоступен на эту дату — тариф не '
                                                     'разрешает его для этого периода, либо в этот день '
                                                     'выезжает другой гость'}
                    )
        if requested_late_checkout and rate_plan:
            if rate_plan.late_checkout_mode == 'manual' and not data.get('late_checkout_fee'):
                raise serializers.ValidationError(
                    {'late_checkout_fee': f'Тариф «{rate_plan.name}» требует указать стоимость позднего выезда вручную'}
                )
            if rate_plan.late_checkout_mode == 'hourly' and not data.get('late_checkout_hours'):
                raise serializers.ValidationError(
                    {'late_checkout_hours': f'Тариф «{rate_plan.name}» требует указать количество часов'}
                )
            if check_out and unit:
                from .utils import is_late_checkout_allowed
                if not is_late_checkout_allowed(rate_plan, unit, check_out, exclude_booking=self.instance):
                    raise serializers.ValidationError(
                        {'requested_late_checkout': 'Поздний выезд недоступен на эту дату — тариф не '
                                                     'разрешает его для этого периода, либо в этот день '
                                                     'заезжает другой гость'}
                    )

        # Доп. услуги — должны быть подключены к юниту (иначе физически
        # недоступны для этой единицы, независимо от тарифа).
        additional_services = data.get('additional_service_ids') or []
        if additional_services and unit:
            from units.models import UnitService
            connected_ids = set(
                UnitService.objects.filter(unit=unit, is_available=True).values_list('service_id', flat=True)
            )
            invalid = [s.id for s in additional_services if s.id not in connected_ids]
            if invalid:
                raise serializers.ValidationError(
                    {'additional_service_ids': f'Услуги {invalid} не подключены к этой единице'}
                )

        return data

    def create(self, validated_data):
        """Создание бронирования с автоматическим расчётом цены"""
        from decimal import Decimal
        from .utils import calculate_price_for_period
        from rateplans.models import round_price

        # Извлекаем guest_ids/additional_service_ids
        guest_ids = validated_data.pop('guest_ids', [])
        additional_services = validated_data.pop('additional_service_ids', [])

        unit = validated_data.get('unit')
        rate_plan = validated_data.get('rate_plan')
        is_manual = validated_data.get('is_manual', False)
        discount_percent = validated_data.get('discount_percent') or 0

        # Рассчитываем цену — только если не задана явно. Обычная бронь
        # всегда считается по rate_plan; ручная бронь с выбранным rate_plan —
        # базовая цена по нему минус/плюс discount_percent; ручная бронь без
        # rate_plan приходит со своей ценой, указанной явно в total_price.
        if unit and rate_plan and not validated_data.get('total_price'):
            base_price = calculate_price_for_period(
                rate_plan, unit, validated_data['check_in'], validated_data['check_out']
            )
            if is_manual and discount_percent:
                base_price = round_price(base_price * (1 - discount_percent / 100), rate_plan.price_rounding)
            validated_data['total_price'] = base_price

        # Доплата за ранний заезд/поздний выезд — по правилам тарифа, поверх
        # стоимости проживания (при early/late_*_mode=manual берётся то, что
        # ввели явно — calculate_*_fee() в этом режиме просто округляет его).
        extra_fees = Decimal('0')
        if rate_plan and validated_data.get('requested_early_checkin'):
            fee = rate_plan.calculate_early_checkin_fee(
                unit, validated_data['check_in'],
                hours=validated_data.get('early_checkin_hours'),
                manual_fee=validated_data.get('early_checkin_fee'),
            )
            validated_data['early_checkin_fee'] = fee
            extra_fees += fee
        if rate_plan and validated_data.get('requested_late_checkout'):
            fee = rate_plan.calculate_late_checkout_fee(
                unit, validated_data['check_out'],
                hours=validated_data.get('late_checkout_hours'),
                manual_fee=validated_data.get('late_checkout_fee'),
            )
            validated_data['late_checkout_fee'] = fee
            extra_fees += fee
        if extra_fees:
            validated_data['total_price'] = (validated_data.get('total_price') or Decimal('0')) + extra_fees

        # Создаём бронирование
        booking = super().create(validated_data)

        # Добавляем гостей
        for i, guest in enumerate(guest_ids):
            is_main = (i == 0)  # Первый гость — основной
            BookingGuest.objects.create(
                booking=booking,
                guest=guest,
                is_main=is_main
            )

        # Услуги: сперва бесплатные/входящие в тариф (без доплаты), затем
        # выбранные гостем платные допы (увеличивают total_price) — порядок
        # важен, чтобы допы не задваивались с уже включёнными.
        from services.utils import attach_included_and_free_services, attach_additional_services
        attach_included_and_free_services(booking)
        if additional_services:
            attach_additional_services(booking, additional_services)

        return booking