# hotels/serializers.py

from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field, inline_serializer
from core.utils import absolute_media_url
from .models import Hotel


class HotelSerializer(serializers.ModelSerializer):
    main_image = serializers.SerializerMethodField()
    media_count = serializers.SerializerMethodField()
    media_url = serializers.SerializerMethodField()
    logo_url = serializers.ReadOnlyField()
    effective = serializers.SerializerMethodField(
        help_text='Значения timezone/language/check_in_time/check_out_time с учётом '
                   'наследования от владельца (см. Hotel.get_effective()) — валюта берётся '
                   'из профиля владельца целиком (User.currency), переопределения на отеле нет.'
    )
    currency = serializers.SerializerMethodField(help_text='Валюта цен отеля — accounts.User.currency владельца')

    class Meta:
        model = Hotel
        fields = [
            'id', 'user', 'name', 'description', 'property_type', 'star_rating', 'website',
            'timezone', 'language', 'check_in_time', 'check_out_time', 'effective', 'currency',
            'phone', 'email', 'country', 'postal_code', 'city', 'address',
            'city_latin', 'address_latin', 'latitude', 'longitude',
            'child_price_age_from', 'child_price_age_to',
            'is_active', 'created_at', 'updated_at',
            'logo_url', 'main_image', 'media_count', 'media_url'
        ]
        read_only_fields = ['user', 'created_at', 'updated_at']
        extra_kwargs = {
            'phone': {'required': True, 'allow_blank': False, 'allow_null': False},
            'email': {'required': True, 'allow_blank': False, 'allow_null': False},
        }

    def validate(self, data):
        from core.utils import validate_child_age_settings
        age_from = data.get('child_price_age_from', getattr(self.instance, 'child_price_age_from', None))
        age_to = data.get('child_price_age_to', getattr(self.instance, 'child_price_age_to', None))
        validate_child_age_settings(age_from, age_to)
        return data

    @extend_schema_field(inline_serializer('HotelEffective', {
        'timezone': serializers.CharField(allow_null=True),
        'language': serializers.CharField(allow_null=True),
        'check_in_time': serializers.CharField(allow_null=True),
        'check_out_time': serializers.CharField(allow_null=True),
    }))
    def get_effective(self, obj):
        from core.constants import INHERIT_FROM_OWNER_FIELDS
        return {field: obj.get_effective(field) for field in sorted(INHERIT_FROM_OWNER_FIELDS)}

    def get_currency(self, obj) -> str:
        return obj.user.currency

    def get_main_image(self, obj) -> str | None:
        main_media = obj.uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return absolute_media_url(main_media.file)
        first_image = obj.uploads.filter(media_type='image').first()
        if first_image and first_image.file:
            return absolute_media_url(first_image.file)
        return None

    def get_media_count(self, obj) -> int:
        return obj.uploads.count()

    def get_media_url(self, obj) -> str:
        return f"/api/v1/hotels/{obj.id}/media/"
