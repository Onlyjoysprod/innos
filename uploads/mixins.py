# uploads/mixins.py
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework import status
from .serializers import UploadSerializer
from .models import Upload
import os
import json


class UploadMixin:
    """
    Миксин для добавления эндпоинтов управления медиа к ViewSet'ам объектов.
    """
    upload_relation_field = None  # должен быть переопределён в классе

    def _get_media_type(self, filename):
        ext = os.path.splitext(filename)[1].lower()
        if ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg']:
            return 'image'
        elif ext in ['.mp4', '.webm', '.avi', '.mov', '.mkv', '.flv', '.wmv']:
            return 'video'
        return 'image'  # по умолчанию

    def _is_owner(self, obj, user):
        """Проверяет, является ли пользователь владельцем объекта."""
        if user.is_superuser:
            return True
        # Определяем владельца в зависимости от модели
        if hasattr(obj, 'user'):
            return obj.user == user
        if hasattr(obj, 'hotel') and hasattr(obj.hotel, 'user'):
            return obj.hotel.user == user
        if hasattr(obj, 'apartment') and hasattr(obj.apartment, 'user'):
            return obj.apartment.user == user
        return False

    @action(detail=True, methods=['get', 'post'], url_path='media')
    def media(self, request, pk=None):
        obj = self.get_object()

        if request.method == 'GET':
            media = obj.uploads.all()
            serializer = UploadSerializer(media, many=True)
            return Response(serializer.data)

        # POST – загрузка одного или нескольких файлов
        if not self._is_owner(obj, request.user):
            return Response({'detail': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        files = request.FILES.getlist('file')
        if not files:
            return Response({'detail': 'No files provided'}, status=status.HTTP_400_BAD_REQUEST)

        # Парсим метаданные (JSON-массив)
        metadata_str = request.data.get('metadata', '[]')
        try:
            metadata = json.loads(metadata_str)
            if not isinstance(metadata, list):
                return Response(
                    {'detail': 'metadata must be a JSON array'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if len(metadata) != len(files):
                return Response({
                    'detail': f'Number of metadata items ({len(metadata)}) does not match number of files ({len(files)})'
                }, status=status.HTTP_400_BAD_REQUEST)
        except json.JSONDecodeError:
            return Response(
                {'detail': 'Invalid JSON in metadata field'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Проверка лимита
        MAX_UPLOADS = 10
        current_count = obj.uploads.count()
        if current_count + len(files) > MAX_UPLOADS:
            return Response({
                'detail': f'Cannot upload {len(files)} files, limit is {MAX_UPLOADS} (already {current_count})'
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
            }
            if self.upload_relation_field:
                data[self.upload_relation_field] = obj.id

            serializer = UploadSerializer(data=data)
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
                'detail': 'Some files failed validation',
                'errors': errors
            }, status=status.HTTP_400_BAD_REQUEST)

        # Все успешно
        serializer = UploadSerializer(created, many=True)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='media')
    def upload_media(self, request, pk=None):
        """
        Загрузить медиафайл для текущего объекта.
        Ожидает multipart/form-data с полем 'file'.
        Дополнительные параметры: media_type, alt_text, order, is_main.
        """
        obj = self.get_object()
        if not self._is_owner(obj, request.user):
            return Response({'detail': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        file = request.FILES.get('file')
        if not file:
            return Response({'detail': 'No file provided'}, status=status.HTTP_400_BAD_REQUEST)

        data = {
            'file': file,
            'media_type': request.data.get('media_type', 'image'),
            'alt_text': request.data.get('alt_text', ''),
            'order': request.data.get('order', 0),
            'is_main': request.data.get('is_main', False),
        }

        # Устанавливаем связь с родительским объектом
        if self.upload_relation_field:
            data[self.upload_relation_field] = obj.id

        serializer = UploadSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['delete', 'patch'], url_path='media/(?P<media_id>[^/.]+)')
    def media_item(self, request, pk=None, media_id=None):
        obj = self.get_object()
        if not self._is_owner(obj, request.user):
            return Response({'detail': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        upload = Upload.objects.filter(**{self.upload_relation_field: obj, 'id': media_id}).first()
        if not upload:
            return Response({'detail': 'Media not found'}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            upload.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        elif request.method == 'PATCH':
            serializer = UploadSerializer(upload, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
