# uploads/serializers.py

from rest_framework import serializers
from .models import Upload


class UploadSerializer(serializers.ModelSerializer):
    """Сериализатор для медиафайлов"""
    file_url = serializers.SerializerMethodField()
    parent_type = serializers.SerializerMethodField()
    parent_id = serializers.SerializerMethodField()

    class Meta:
        model = Upload
        fields = [
            'id', 'file', 'file_url', 'media_type', 'alt_text',
            'order', 'is_main', 'parent_type', 'parent_id',
            'user', 'hotel', 'room', 'apartment',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'user': {'required': False, 'allow_null': True, 'write_only': True},
            'hotel': {'required': False, 'allow_null': True, 'write_only': True},
            'room': {'required': False, 'allow_null': True, 'write_only': True},
            'apartment': {'required': False, 'allow_null': True, 'write_only': True},
        }

    def get_file_url(self, obj) -> str | None:
        """Получить URL файла"""
        if obj.file:
            return obj.file.url
        return None

    def get_parent_type(self, obj) -> str | None:
        """Получить тип родительского объекта"""
        if obj.user:
            return 'user'
        elif obj.hotel:
            return 'hotel'
        elif obj.room:
            return 'room'
        elif obj.apartment:
            return 'apartment'
        return None

    def get_parent_id(self, obj) -> int | None:
        """Получить ID родительского объекта"""
        if obj.user:
            return obj.user.id
        elif obj.hotel:
            return obj.hotel.id
        elif obj.room:
            return obj.room.id
        elif obj.apartment:
            return obj.apartment.id
        return None