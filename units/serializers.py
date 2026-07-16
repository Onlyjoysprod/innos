# units/serializers.py

from rest_framework import serializers
from core.utils import absolute_media_url
from hotels.models import Hotel
from .models import Unit, UnitCategory, UnitService


class UnitCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitCategory
        fields = [
            'id', 'hotel', 'name', 'description', 'use_shared_media', 'is_active',
            'child_price_age_from', 'child_price_age_to',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        self.fields['hotel'].queryset = Hotel.objects.filter(user=user.effective_owner)

    def validate(self, data):
        from core.utils import validate_child_age_settings
        age_from = data.get('child_price_age_from', getattr(self.instance, 'child_price_age_from', None))
        age_to = data.get('child_price_age_to', getattr(self.instance, 'child_price_age_to', None))
        validate_child_age_settings(age_from, age_to)
        return data


class UnitSerializer(serializers.ModelSerializer):
    main_image = serializers.SerializerMethodField()
    media_count = serializers.SerializerMethodField()
    media_url = serializers.SerializerMethodField()
    effective = serializers.SerializerMethodField(
        help_text='Значения полей с учётом наследования от отеля (для единиц отеля) '
                   'или собственные значения (для самостоятельных единиц)'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'owner', 'category', 'name', 'description',
            'adult_capacity', 'child_capacity', 'area', 'floor', 'is_active',
            *Unit.OVERRIDE_FIELDS,
            'child_price_age_from', 'child_price_age_to',
            'effective',
            'main_image', 'media_count', 'media_url',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['owner', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        owner = user.effective_owner
        self.fields['hotel'].queryset = Hotel.objects.filter(user=owner)
        self.fields['category'].queryset = UnitCategory.objects.filter(hotel__user=owner)

    def validate(self, data):
        from core.utils import validate_child_age_settings
        age_from = data.get('child_price_age_from', getattr(self.instance, 'child_price_age_from', None))
        age_to = data.get('child_price_age_to', getattr(self.instance, 'child_price_age_to', None))
        validate_child_age_settings(age_from, age_to)

        # Время заезда/выезда критично для расчётов (ранний заезд/поздний
        # выезд и т.д.) и не может остаться незаполненным. Для единицы отеля
        # оно всегда берётся у отеля (см. Unit.clean() — там же наоборот,
        # заполнять эти поля запрещено); обязательны они только для
        # самостоятельной единицы (без отеля), где взять их больше неоткуда.
        hotel = data.get('hotel', getattr(self.instance, 'hotel', None))
        if not hotel:
            missing = [
                field for field in ('check_in_time', 'check_out_time')
                if data.get(field, getattr(self.instance, field, None)) is None
            ]
            if missing:
                raise serializers.ValidationError({
                    field: 'Обязательно для самостоятельной единицы (без отеля)' for field in missing
                })
        return data

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_main_image(self, obj) -> str | None:
        uploads = obj.get_effective_uploads()
        main_media = uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return absolute_media_url(main_media.file)
        first_image = uploads.filter(media_type='image').first()
        if first_image and first_image.file:
            return absolute_media_url(first_image.file)
        return None

    def get_media_count(self, obj) -> int:
        return obj.get_effective_uploads().count()

    def get_media_url(self, obj) -> str:
        return f"/api/v1/units/{obj.id}/media/"


class UnitServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(
        source='service.price', max_digits=10, decimal_places=2, read_only=True
    )

    class Meta:
        model = UnitService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']
