from rest_framework import serializers
from .models import Hotel, Room, Service, RoomService, Guest, Booking


class HotelSerializer(serializers.ModelSerializer):
    class Meta:
        model = Hotel
        fields = '__all__'
        read_only_fields = ['user', 'created_at', 'updated_at']


class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class ServiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Service
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class RoomServiceSerializer(serializers.ModelSerializer):
    room_name = serializers.CharField(source='room.name', read_only=True)
    service_name = serializers.CharField(source='service.name', read_only=True)

    class Meta:
        model = RoomService
        fields = '__all__'
        read_only_fields = ['created_at']


class GuestSerializer(serializers.ModelSerializer):
    class Meta:
        model = Guest
        fields = ['id', 'first_name', 'last_name', 'email', 'phone', 'passport_number', 'comment', 'created_at']
        read_only_fields = ['id', 'created_at']


class BookingSerializer(serializers.ModelSerializer):
    guest_data = GuestSerializer(source='guest', read_only=True)

    class Meta:
        model = Booking
        fields = [
            'id', 'room', 'guest', 'guest_data',
            'check_in', 'check_out', 'guests_count',
            'total_price', 'status', 'comment', 'created_at'
        ]
        read_only_fields = ['total_price', 'created_at', 'updated_at']

    def validate(self, data):
        room = data.get('room')
        check_in = data.get('check_in')
        check_out = data.get('check_out')

        if check_in >= check_out:
            raise serializers.ValidationError({
                'detail': 'Дата выезда должна быть позже даты заезда'
            })

        from .utils import is_room_available
        if not is_room_available(room, check_in, check_out):
            raise serializers.ValidationError({
                'detail': 'Номер занят на выбранные даты'
            })

        return data

    def create(self, validated_data):
        # Создаём гостя из переданных данных
        guest_data = self.context.get('guest_data')
        if guest_data:
            guest, _ = Guest.objects.get_or_create(
                email=guest_data.get('email'),
                defaults={
                    'first_name': guest_data.get('first_name'),
                    'last_name': guest_data.get('last_name'),
                    'phone': guest_data.get('phone'),
                }
            )
            validated_data['guest'] = guest

        return super().create(validated_data)
