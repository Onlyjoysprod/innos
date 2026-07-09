# bookings/serializers.py

from rest_framework import serializers
from .models import Guest, Booking, BookingGuest, BookingService
from hotels.models import Room
from apartments.models import Apartment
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

    room_data = serializers.SerializerMethodField()
    apartment_data = serializers.SerializerMethodField()
    booking_guests = BookingGuestSerializer(many=True, read_only=True)
    booking_services = BookingServiceSerializer(many=True, read_only=True)

    # 👇 Добавляем поле для основного гостя (для чтения)
    main_guest = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            'id', 'room', 'room_data', 'apartment', 'apartment_data',
            'guest_ids',
            'check_in', 'check_out', 'guests_count',
            'total_price', 'status', 'comment',
            'booking_guests', 'booking_services',
            'main_guest', 'guest_data',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'total_price', 'main_guest', 'guest_data',
            'created_at', 'updated_at'
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        # Гостя можно привязать к брони, только если он "ваш" (создан вами) —
        # иначе можно было бы подставить чужой guest_id, зная его id.
        # (request.user.is_authenticated исключает анонимного пользователя,
        # в т.ч. фейковый запрос при генерации OpenAPI-схемы.)
        if request and request.user.is_authenticated and not request.user.is_superuser:
            self.fields['guest_ids'].child.queryset = Guest.objects.filter(created_by=request.user)

    def get_main_guest(self, obj) -> dict | None:
        """Получить основного гостя"""
        main = obj.booking_guests.filter(is_main=True).first()
        if main:
            return GuestSerializer(main.guest).data
        return None

    def get_room_data(self, obj) -> dict | None:
        """Получить данные номера"""
        if obj.room:
            return {
                'id': obj.room.id,
                'name': obj.room.name,
                'hotel': {
                    'id': obj.room.hotel.id,
                    'name': obj.room.hotel.name,
                }
            }
        return None

    def get_apartment_data(self, obj) -> dict | None:
        """Получить данные апартаментов"""
        if obj.apartment:
            return {
                'id': obj.apartment.id,
                'name': obj.apartment.name,
                'city': obj.apartment.city,
            }
        return None

    def validate(self, data):
        """Проверка перед созданием/обновлением бронирования"""
        room = data.get('room')
        apartment = data.get('apartment')
        guest_ids = data.get('guest_ids', [])
        check_in = data.get('check_in')
        check_out = data.get('check_out')

        # Проверка: указан либо номер, либо апартаменты
        if not room and not apartment:
            raise serializers.ValidationError(
                'Необходимо указать номер или апартаменты'
            )
        if room and apartment:
            raise serializers.ValidationError(
                'Нельзя указать и номер, и апартаменты одновременно'
            )

        # Проверка: указаны гости
        if not guest_ids:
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

        # Проверка: доступность номера/апартаментов
        if room:
            from .utils import is_available_for_dates
            if not is_available_for_dates(room, check_in, check_out, self.instance):
                raise serializers.ValidationError(
                    f'Номер "{room.name}" занят на выбранные даты'
                )
        elif apartment:
            from .utils import is_available_for_dates
            if not is_available_for_dates(apartment, check_in, check_out, self.instance):
                raise serializers.ValidationError(
                    f'Апартаменты "{apartment.name}" заняты на выбранные даты'
                )

        return data

    def create(self, validated_data):
        """Создание бронирования с автоматическим расчётом цены"""
        from .utils import calculate_price_for_period

        # Извлекаем guest_ids
        guest_ids = validated_data.pop('guest_ids', [])

        # Рассчитываем цену
        bookable = validated_data.get('room') or validated_data.get('apartment')
        if bookable:
            total_price = calculate_price_for_period(
                bookable,
                validated_data['check_in'],
                validated_data['check_out']
            )
            validated_data['total_price'] = total_price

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

        return booking