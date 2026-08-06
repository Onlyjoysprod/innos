# units/serializers.py

from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field, inline_serializer
from core.permissions import get_effective_owner
from core.utils import absolute_media_url
from hotels.models import Hotel
from .models import Unit, UnitCategory, UnitService, CategoryService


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
        if not (user and user.is_authenticated):
            return
        self.fields['hotel'].queryset = Hotel.objects.filter(user=get_effective_owner(request))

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
    currency = serializers.SerializerMethodField(
        help_text='Валюта цен юнита — accounts.User.currency владельца (obj.user: hotel.user либо owner, '
                   'не своё поле — валюта account-wide, переопределения на юните/отеле нет)'
    )

    class Meta:
        model = Unit
        fields = [
            'id', 'hotel', 'owner', 'category', 'name', 'description',
            'adult_capacity', 'child_capacity', 'area', 'floor', 'is_active',
            *Unit.OVERRIDE_FIELDS,
            'child_price_age_from', 'child_price_age_to',
            'effective', 'currency',
            'main_image', 'media_count', 'media_url',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['owner', 'created_at', 'updated_at']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        owner = get_effective_owner(request)
        self.fields['hotel'].queryset = Hotel.objects.filter(user=owner)
        self.fields['category'].queryset = UnitCategory.objects.filter(hotel__user=owner)

    def validate(self, data):
        from core.utils import validate_child_age_settings
        age_from = data.get('child_price_age_from', getattr(self.instance, 'child_price_age_from', None))
        age_to = data.get('child_price_age_to', getattr(self.instance, 'child_price_age_to', None))
        validate_child_age_settings(age_from, age_to)
        return data

    @extend_schema_field(inline_serializer('UnitEffective', {
        'star_rating': serializers.IntegerField(allow_null=True),
        'timezone': serializers.CharField(allow_null=True),
        'check_in_time': serializers.CharField(allow_null=True),
        'check_out_time': serializers.CharField(allow_null=True),
        'language': serializers.CharField(allow_null=True),
        'website': serializers.CharField(allow_null=True),
        'phone': serializers.CharField(allow_null=True),
        'email': serializers.CharField(allow_null=True),
        'country': serializers.CharField(allow_null=True),
        'postal_code': serializers.CharField(allow_null=True),
        'city': serializers.CharField(allow_null=True),
        'address': serializers.CharField(allow_null=True),
        'city_latin': serializers.CharField(allow_null=True),
        'address_latin': serializers.CharField(allow_null=True),
        'latitude': serializers.CharField(allow_null=True),
        'longitude': serializers.CharField(allow_null=True),
    }))
    def get_effective(self, obj):
        return {field: obj.get_effective(field) for field in Unit.OVERRIDE_FIELDS}

    def get_currency(self, obj) -> str:
        return obj.user.currency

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


class CategoryServiceSerializer(serializers.ModelSerializer):
    """
    Аналог UnitServiceSerializer, но на уровне категории — услуга,
    подключённая так, сразу доступна (с учётом переопределений, см.
    services.utils.get_effective_unit_services) всем единицам категории.
    """
    service_name = serializers.CharField(source='service.name', read_only=True)
    service_price = serializers.DecimalField(
        source='service.price', max_digits=10, decimal_places=2, read_only=True
    )

    class Meta:
        model = CategoryService
        fields = ['id', 'service', 'service_name', 'service_price', 'is_available', 'created_at']
        read_only_fields = ['id', 'created_at']


class EffectiveUnitServiceSerializer(serializers.Serializer):
    """
    Ответ UnitViewSet.effective_services — итоговый (после объединения
    юнит+категория) список услуг юнита с указанием источника, чтобы фронт
    мог показать, откуда взялась запись и что переопределяет что.
    """
    service = serializers.IntegerField(source='service.id')
    service_name = serializers.CharField(source='service.name')
    service_price = serializers.DecimalField(source='service.price', max_digits=10, decimal_places=2)
    is_available = serializers.BooleanField()
    source = serializers.ChoiceField(
        choices=['unit', 'category'],
        help_text='unit — подключена напрямую к этому юниту (переопределяет категорию, если та же '
                   'услуга есть и там); category — подключена только через категорию юнита.'
    )
