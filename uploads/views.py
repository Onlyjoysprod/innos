# uploads/views.py

from django.db import models
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from core.permissions import HasActiveSubscription, get_effective_owner
from .models import Upload
from .serializers import UploadSerializer, UploadLimitsSerializer


class UploadViewSet(viewsets.ModelViewSet):
    queryset = Upload.objects.none()
    serializer_class = UploadSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            if not owner:
                return Upload.objects.none()
            avatar_owner = owner
        else:
            # Аватар — личный, привязан к конкретному логину (request.user), а
            # не к аккаунту целиком; отель/юнит/категория — общие объекты
            # аккаунта, видны через effective_owner (свои у менеджера объекты
            # отсутствуют).
            owner = user.effective_owner
            avatar_owner = user
        return Upload.objects.filter(
            models.Q(user=avatar_owner) |
            models.Q(hotel__user=owner) |
            models.Q(unit__hotel__user=owner) |
            models.Q(unit__owner=owner) |
            models.Q(category__hotel__user=owner)
        ).distinct()

    @extend_schema(responses=UploadLimitsSerializer)
    @action(detail=False, methods=['get'])
    def limits(self, request):
        """
        Лимиты загрузки (расширения/размер/количество) — чтобы фронт мог
        провалидировать файл до отправки и показать понятную подсказку, не
        дожидаясь ответа 400 от сервера. Те же значения, что реально
        проверяются в Upload.clean()/_validate_file_size() — единый
        источник правды, см. uploads/models.py.
        """
        return Response({
            'allowed_extensions': Upload.ALLOWED_EXTENSIONS,
            'max_file_size_mb': Upload.MAX_FILE_SIZE_MB,
            'max_uploads_per_object': Upload.MAX_UPLOADS_PER_OBJECT,
            'max_avatar_per_user': Upload.MAX_AVATAR_PER_USER,
            'max_logo_per_object': Upload.MAX_LOGO_PER_OBJECT,
        })

    @extend_schema(responses=UploadSerializer(many=True))
    @action(detail=False, methods=['get'])
    def by_object(self, request):
        """
        Получить медиа по object_id и object_type
        GET /api/uploads/by_object/?object_type=hotel&object_id=1
        """
        object_type = request.query_params.get('object_type')
        object_id = request.query_params.get('object_id')

        if not object_type or not object_id:
            raise ValidationError({'detail': _('Необходимо указать object_type и object_id')})

        # Строим фильтр
        filter_map = {
            'user': {'user_id': object_id},
            'hotel': {'hotel_id': object_id},
            'unit': {'unit_id': object_id},
            'category': {'category_id': object_id},
        }

        if object_type not in filter_map:
            raise ValidationError({
                'detail': _('Недопустимый object_type: %(object_type)s. Доступны: user, hotel, unit, category') % {
                    'object_type': object_type,
                }
            })

        queryset = self.get_queryset().filter(**filter_map[object_type])
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)