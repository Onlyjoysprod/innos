# hotels/serializers.py

from rest_framework import serializers
from .models import Hotel, Room, RoomPrice, RoomService
from uploads.models import Upload


class HotelSerializer(serializers.ModelSerializer):
    main_image = serializers.SerializerMethodField()
    media_count = serializers.SerializerMethodField()
    media_url = serializers.SerializerMethodField()

    class Meta:
        model = Hotel
        fields = [
            'id', 'user', 'name', 'description', 'address', 'city',
            'country', 'phone', 'email', 'website', 'is_active',
            'created_at', 'updated_at',
            'main_image', 'media_count', 'media_url'
        ]
        read_only_fields = ['user', 'created_at', 'updated_at']

    def get_main_image(self, obj) -> str | None:
        main_media = obj.uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return main_media.file.url
        first_image = obj.uploads.filter(media_type='image').first()
        if first_image and first_image.file:
            return first_image.file.url
        return None

    def get_media_count(self, obj) -> int:
        return obj.uploads.count()

    def get_media_url(self, obj) -> str:
        return f"/api/hotels/{obj.id}/media/"


class RoomSerializer(serializers.ModelSerializer):
    main_image = serializers.SerializerMethodField()
    media_count = serializers.SerializerMethodField()
    media_url = serializers.SerializerMethodField()

    class Meta:
        model = Room
        fields = [
            'id', 'hotel', 'name', 'description', 'capacity',
            'is_available', 'check_in_time', 'check_out_time',
            'created_at', 'updated_at',
            'main_image', 'media_count', 'media_url'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_main_image(self, obj) -> str | None:
        main_media = obj.uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return main_media.file.url
        first_image = obj.uploads.filter(media_type='image').first()
        if first_image and first_image.file:
            return first_image.file.url
        return None

    def get_media_count(self, obj) -> int:
        return obj.uploads.count()

    def get_media_url(self, obj) -> str:
        return f"/api/rooms/{obj.id}/media/"


class RoomPriceSerializer(serializers.ModelSerializer):
    """Сериализатор для цен номеров"""
    class Meta:
        model = RoomPrice
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class RoomServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(
        source='service.price',
        max_digits=10,
        decimal_places=2,
        read_only=True
    )

    class Meta:
        model = RoomService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']