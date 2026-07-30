# uploads/mixins.py
from django.utils.translation import gettext_lazy as _
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework import status
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes
from .serializers import UploadSerializer, MediaUploadRequestSerializer
from .models import Upload
import os
import json


class UploadMixin:
    """
    Миксин для добавления эндпоинтов управления медиа к ViewSet'ам объектов.
    """
    upload_relation_field = None  # должен быть переопределён в классе

    # ViewSet'ы, которым нужен свой pagination_class для обычного list() (например
    # ConfigurablePageSizePagination с ?page_size=), должны переопределять ИМЕННО
    # это поле, а не pagination_class напрямую — plain-атрибут pagination_class на
    # самом ViewSet'е (первом в MRO) заслонил бы property ниже и сломал бы схему
    # media() (см. history: так уже случалось с UnitViewSet/UnitCategoryViewSet).
    list_pagination_class = None

    # Другие кастомные @action, которые тоже всегда возвращают простой список
    # (Response(serializer.data), без paginate_queryset()) — расширяется в
    # наследниках (см. UnitViewSet.add_service/services). Просто передать
    # pagination_class=None в @action() не получится: pagination_class здесь
    # property без сеттера, @action попытается присвоить атрибут и упадёт
    # AttributeError.
    unpaginated_actions = {'media'}

    @property
    def pagination_class(self):
        """
        media() (и другие unpaginated_actions) всегда возвращает простой
        список (Response(serializer.data) без paginate_queryset()), а не
        пагинированную страницу — в отличие от обычного list(). drf-spectacular
        берёт этот атрибут по self.view.pagination_class, не различая action,
        и без этого переопределения оборачивал бы схему ответа в
        Paginated<X>List, что не соответствует реальному ответу (self.action
        здесь надёжен: тот же атрибут, по которому сам drf-spectacular
        отличает action='list').
        """
        if getattr(self, 'action', None) in self.unpaginated_actions:
            return None
        if self.list_pagination_class is not None:
            return self.list_pagination_class
        return super().pagination_class

    def _get_media_type(self, filename):
        ext = os.path.splitext(filename)[1].lower()
        for media_type, extensions in Upload.ALLOWED_EXTENSIONS.items():
            if ext in extensions:
                return media_type
        return 'image'  # по умолчанию, если расширение не распознано

    def _is_owner(self, obj, user):
        """Проверяет, является ли пользователь владельцем объекта (или его менеджером)."""
        if user.is_superuser:
            return True
        owner = user.effective_owner
        # Определяем владельца в зависимости от модели
        if hasattr(obj, 'user'):
            return obj.user == owner
        if hasattr(obj, 'hotel') and hasattr(obj.hotel, 'user'):
            return obj.hotel.user == owner
        return False

    @extend_schema(methods=['GET'], responses=UploadSerializer(many=True))
    @extend_schema(
        methods=['POST'],
        request={'multipart/form-data': MediaUploadRequestSerializer},
        responses={201: UploadSerializer(many=True)},
    )
    @action(detail=True, methods=['get', 'post'], url_path='media')
    def media(self, request, pk=None):
        obj = self.get_object()

        if request.method == 'GET':
            # Unit подменяет медиа категории вместо своих, если у категории
            # включён режим общих фото/видео — остальные родители media
            # такого метода не имеют, тогда просто отдаём свои uploads.
            get_effective = getattr(obj, 'get_effective_uploads', None)
            media = get_effective() if get_effective else obj.uploads.all()
            serializer = UploadSerializer(media, many=True)
            return Response(serializer.data)

        # POST – загрузка одного или нескольких файлов
        if not self._is_owner(obj, request.user):
            return Response({'detail': _('Доступ запрещён')}, status=status.HTTP_403_FORBIDDEN)

        files = request.FILES.getlist('file')
        if not files:
            return Response({'detail': _('Не переданы файлы')}, status=status.HTTP_400_BAD_REQUEST)

        # Парсим метаданные (JSON-массив)
        metadata_str = request.data.get('metadata', '[]')
        try:
            metadata = json.loads(metadata_str)
            if not isinstance(metadata, list):
                return Response(
                    {'detail': _('metadata должен быть JSON-массивом')},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if len(metadata) != len(files):
                return Response({
                    'detail': _(
                        'Количество элементов metadata (%(metadata_count)s) не совпадает '
                        'с количеством файлов (%(files_count)s)'
                    ) % {'metadata_count': len(metadata), 'files_count': len(files)}
                }, status=status.HTTP_400_BAD_REQUEST)
        except json.JSONDecodeError:
            return Response(
                {'detail': _('Некорректный JSON в поле metadata')},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Проверка лимита (быстрый предварительный отказ всей пачки целиком;
        # финальную проверку всё равно делает Upload.clean() на каждый файл)
        max_uploads = Upload.MAX_UPLOADS_PER_OBJECT
        current_count = obj.uploads.count()
        if current_count + len(files) > max_uploads:
            return Response({
                'detail': _('Нельзя загрузить %(count)s файлов, лимит %(max)s (уже загружено %(current)s)') % {
                    'count': len(files), 'max': max_uploads, 'current': current_count,
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        created = []
        errors = []

        for i, file in enumerate(files):
            meta = metadata[i] if i < len(metadata) else {}

            # Автоопределение типа, если не передан в метаданных
            media_type = meta.get('media_type') or self._get_media_type(file.name)

            data = {
                'file': file,
                'media_type': media_type,
                'alt_text': meta.get('alt_text', ''),
                'order': meta.get('order', 0),
                'is_main': meta.get('is_main', False),
                'is_logo': meta.get('is_logo', False),
            }
            if self.upload_relation_field:
                data[self.upload_relation_field] = obj.id

            serializer = UploadSerializer(data=data, context={'request': request})
            if serializer.is_valid():
                created.append(serializer.save())
            else:
                errors.append({
                    'filename': file.name,
                    'errors': serializer.errors
                })

        # Если есть ошибки, удаляем всё созданное (атомарность)
        if errors:
            for item in created:
                item.delete()
            return Response({
                'detail': _('Часть файлов не прошла валидацию'),
                'errors': errors
            }, status=status.HTTP_400_BAD_REQUEST)

        # Все успешно
        serializer = UploadSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(parameters=[OpenApiParameter('media_id', OpenApiTypes.INT, OpenApiParameter.PATH)])
    @extend_schema(methods=['PATCH'], request=UploadSerializer, responses=UploadSerializer)
    @extend_schema(methods=['DELETE'], responses=None)
    @action(detail=True, methods=['delete', 'patch'], url_path='media/(?P<media_id>[^/.]+)')
    def media_item(self, request, pk=None, media_id=None):
        obj = self.get_object()
        if not self._is_owner(obj, request.user):
            return Response({'detail': _('Доступ запрещён')}, status=status.HTTP_403_FORBIDDEN)

        upload = Upload.objects.filter(**{self.upload_relation_field: obj, 'id': media_id}).first()
        if not upload:
            return Response({'detail': _('Медиафайл не найден')}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            upload.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        elif request.method == 'PATCH':
            serializer = UploadSerializer(upload, data=request.data, partial=True, context={'request': request})
            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
