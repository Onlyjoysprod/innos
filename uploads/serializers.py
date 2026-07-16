# uploads/serializers.py

from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework import serializers
from core.permissions import get_effective_owner
from core.utils import absolute_media_url
from hotels.models import Hotel
from units.models import Unit, UnitCategory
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
            'order', 'is_main', 'is_logo', 'parent_type', 'parent_id',
            'user', 'hotel', 'unit', 'category',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'user': {'required': False, 'allow_null': True, 'write_only': True},
            'hotel': {'required': False, 'allow_null': True, 'write_only': True},
            'unit': {'required': False, 'allow_null': True, 'write_only': True},
            'category': {'required': False, 'allow_null': True, 'write_only': True},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Без этого пользователь мог бы передать hotel/unit/category/user
        # чужого владельца и привязать (или переподвесить существующую)
        # загрузку на чужой объект — DRF по умолчанию не ограничивает
        # queryset PK-полей владельцем.
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        # Отель/юнит/категория — общие объекты аккаунта (у менеджера видны
        # через effective_owner); user (аватар) — личный логин. Суперпользователь
        # действует через X-Act-As-User — аватар в этом случае относится к
        # выбранному владельцу, а не к самому суперпользователю.
        owner = get_effective_owner(request)
        avatar_owner = owner if user.is_superuser else user
        self.fields['hotel'].queryset = Hotel.objects.filter(user=owner)
        self.fields['unit'].queryset = Unit.objects.filter(Q(hotel__user=owner) | Q(owner=owner))
        self.fields['category'].queryset = UnitCategory.objects.filter(hotel__user=owner)
        self.fields['user'].queryset = User.objects.filter(pk=avatar_owner.pk) if avatar_owner else User.objects.none()

    def get_file_url(self, obj) -> str | None:
        """Получить URL файла"""
        return absolute_media_url(obj.file)

    def get_parent_type(self, obj) -> str | None:
        """Получить тип родительского объекта"""
        if obj.user:
            return 'user'
        elif obj.hotel:
            return 'hotel'
        elif obj.unit:
            return 'unit'
        elif obj.category:
            return 'category'
        return None

    def get_parent_id(self, obj) -> int | None:
        """Получить ID родительского объекта"""
        if obj.user:
            return obj.user.id
        elif obj.hotel:
            return obj.hotel.id
        elif obj.unit:
            return obj.unit.id
        elif obj.category:
            return obj.category.id
        return None


class MediaUploadRequestSerializer(serializers.Serializer):
    """
    Только для документации схемы (OpenAPI) — реальный парсинг в
    UploadMixin.media() идёт напрямую через request.FILES/request.data,
    этот сериализатор нигде не валидирует запрос по-настоящему.
    """
    file = serializers.ListField(
        child=serializers.FileField(),
        help_text='Один или несколько файлов — повторить поле "file" для каждого (multipart/form-data)',
    )
    metadata = serializers.CharField(
        required=False, default='[]',
        help_text='JSON-массив объектов метаданных, по одному на файл, в том же порядке: '
                   '[{"media_type"?, "alt_text"?, "order"?, "is_main"?, "is_logo"?}, ...]',
    )


class UploadLimitsSerializer(serializers.Serializer):
    """Только для документации схемы — см. UploadViewSet.limits."""
    allowed_extensions = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        help_text='Разрешённые расширения файлов по media_type',
    )
    max_file_size_mb = serializers.DictField(
        child=serializers.IntegerField(), help_text='Максимальный размер файла (МБ) по media_type',
    )
    max_uploads_per_object = serializers.IntegerField()
    max_avatar_per_user = serializers.IntegerField()
    max_logo_per_object = serializers.IntegerField()
