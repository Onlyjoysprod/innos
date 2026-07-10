# uploads/serializers.py

from django.contrib.auth import get_user_model
from rest_framework import serializers
from hotels.models import Hotel, Room
from apartments.models import Apartment
from .models import Upload

User = get_user_model()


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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Без этого пользователь мог бы передать hotel/room/apartment/user
        # чужого владельца и привязать (или переподвесить существующую)
        # загрузку на чужой объект — DRF по умолчанию не ограничивает
        # queryset PK-полей владельцем. Суперпользователю ограничение не нужно.
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        self.fields['hotel'].queryset = Hotel.objects.filter(user=user)
        self.fields['room'].queryset = Room.objects.filter(hotel__user=user)
        self.fields['apartment'].queryset = Apartment.objects.filter(user=user)
        self.fields['user'].queryset = User.objects.filter(pk=user.pk)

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
