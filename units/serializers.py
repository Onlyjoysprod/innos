# units/serializers.py

from rest_framework import serializers
from hotels.models import Hotel
from .models import Unit, UnitCategory, UnitPrice, UnitService


class UnitCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitCategory
        fields = ['id', 'hotel', 'name', 'description', 'use_shared_media', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated) or user.is_superuser:
            return
        self.fields['hotel'].queryset = Hotel.objects.filter(user=user.effective_owner)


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
            'capacity', 'area', 'floor', 'is_active',
            *Unit.OVERRIDE_FIELDS,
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

    def get_effective(self, obj) -> dict:
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_main_image(self, obj) -> str | None:
        uploads = obj.get_effective_uploads()
        main_media = uploads.filter(is_main=True, media_type='image').first()
        if main_media and main_media.file:
            return main_media.file.url
        first_image = uploads.filter(media_type='image').first()
        if first_image and first_image.file:
            return first_image.file.url
        return None

    def get_media_count(self, obj) -> int:
        return obj.get_effective_uploads().count()

    def get_media_url(self, obj) -> str:
        return f"/api/v1/units/{obj.id}/media/"


class UnitPriceSerializer(serializers.ModelSerializer):
    class Meta:
        model = UnitPrice
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']


class UnitServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(
        source='service.price', max_digits=10, decimal_places=2, read_only=True
    )

    class Meta:
        model = UnitService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']
