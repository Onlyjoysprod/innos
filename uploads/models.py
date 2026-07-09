# uploads/models.py

import os
from django.db import models
from django.core.exceptions import ValidationError
from django.db.models import Q
from .utils import get_upload_path


class Upload(models.Model):
    """
    Универсальная модель для хранения загруженных файлов (изображения, видео, документы)
    """
    MEDIA_TYPES = [
        ('image', 'Изображение'),
        ('video', 'Видео'),
        ('document', 'Документ'),
        ('audio', 'Аудио'),
    ]

    # Связь с родительским объектом
    user = models.ForeignKey(
        'accounts.User',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Пользователь (аватар)'
    )
    hotel = models.ForeignKey(
        'hotels.Hotel',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Отель'
    )
    room = models.ForeignKey(
        'hotels.Room',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Номер'
    )
    apartment = models.ForeignKey(
        'apartments.Apartment',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Апартаменты'
    )

    # Основные поля
    file = models.FileField(
        upload_to=get_upload_path,
        verbose_name='Файл'
    )
    media_type = models.CharField(
        max_length=20,
        choices=MEDIA_TYPES,
        default='image',
        verbose_name='Тип медиа'
    )
    alt_text = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name='Alt текст'
    )
    order = models.PositiveIntegerField(
        default=0,
        verbose_name='Порядок отображения'
    )
    is_main = models.BooleanField(
        default=False,
        verbose_name='Основное изображение'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Карта разрешённых расширений
    ALLOWED_EXTENSIONS = {
        'image': ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg'],
        'video': ['.mp4', '.webm', '.avi', '.mov', '.mkv', '.flv', '.wmv'],
        'document': ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt', '.rtf'],
        'audio': ['.mp3', '.wav', '.ogg', '.flac', '.aac'],
    }

    class Meta:
        db_table = 'uploads'
        verbose_name = 'Загрузка'
        verbose_name_plural = 'Загрузки'
        ordering = ['order', 'created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                        Q(user__isnull=False) |
                        Q(hotel__isnull=False) |
                        Q(room__isnull=False) |
                        Q(apartment__isnull=False)
                ),
                name='upload_has_parent'
            ),
        ]

    def __str__(self):
        parent = self.user or self.hotel or self.room or self.apartment
        return f"Загрузка для {parent}" if parent else f"Загрузка #{self.id}"

    def clean(self):
        """Проверка: загрузка должна быть привязана к чему-то одному"""
        count = sum([
            bool(self.user_id),
            bool(self.hotel_id),
            bool(self.room_id),
            bool(self.apartment_id)
        ])
        if count == 0:
            raise ValidationError('Загрузка должна быть привязана к пользователю, отелю, номеру или апартаментам')
        if count > 1:
            raise ValidationError('Загрузка может быть привязана только к одному объекту')

        # Проверяем расширение файла
        if self.file:
            ext = os.path.splitext(self.file.name)[1].lower()
            allowed = self.ALLOWED_EXTENSIONS.get(self.media_type, [])

            if ext not in allowed:
                raise ValidationError({
                    'file': f'Недопустимый тип файла для {self.get_media_type_display()}. '
                            f'Разрешены: {", ".join(allowed)}'
                })

        # Проверяем, что media_type соответствует объекту
        self._validate_media_type_for_parent()

    def _validate_media_type_for_parent(self):
        """
        Проверяет, разрешён ли тип медиа для родительского объекта.
        """
        if self.user:
            # Аватар: только изображения
            if self.media_type != 'image':
                raise ValidationError({
                    'media_type': 'Для аватара разрешены только изображения'
                })
        elif self.hotel:
            # Отель: только изображения
            if self.media_type != 'image':
                raise ValidationError({
                    'media_type': 'Для отелей разрешены только изображения'
                })
        elif self.room:
            # Номер: изображения и видео
            if self.media_type not in ['image', 'video']:
                raise ValidationError({
                    'media_type': 'Для номеров разрешены изображения и видео'
                })
        elif self.apartment:
            # Апартаменты: изображения, видео, документы
            if self.media_type not in ['image', 'video', 'document']:
                raise ValidationError({
                    'media_type': 'Для апартаментов разрешены изображения, видео и документы'
                })

    def save(self, *args, **kwargs):
        self.full_clean()

        # Проверяем ограничение на количество загрузок
        MAX_UPLOADS = 10
        if self.user:
            # У аватара — максимум 1 файл (новый заменяет старый на уровне view)
            if not self.pk and self.user.uploads.exclude(id=self.id).count() >= 1:
                raise ValidationError('У пользователя не может быть больше 1 аватара')
        elif self.hotel:
            if self.hotel.uploads.count() >= MAX_UPLOADS:
                raise ValidationError(f'У отеля не может быть больше {MAX_UPLOADS} файлов')
        elif self.room:
            if self.room.uploads.count() >= MAX_UPLOADS:
                raise ValidationError(f'У номера не может быть больше {MAX_UPLOADS} файлов')
        elif self.apartment:
            if self.apartment.uploads.count() >= MAX_UPLOADS:
                raise ValidationError(f'У апартаментов не может быть больше {MAX_UPLOADS} файлов')

        # Если это основное изображение, сбрасываем is_main у других
        if self.is_main and self.media_type == 'image':
            if self.hotel:
                self.hotel.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
            elif self.room:
                self.room.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
            elif self.apartment:
                self.apartment.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)

        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """
        При удалении загрузки удаляем файл с диска и пустые папки
        """
        if self.file:
            try:
                import os
                file_path = self.file.path
                dir_path = os.path.dirname(file_path)

                # Удаляем файл
                self.file.delete(save=False)

                # Удаляем пустые папки
                self._remove_empty_dirs(dir_path)
            except Exception:
                pass
        super().delete(*args, **kwargs)

    def _remove_empty_dirs(self, dir_path):
        """Рекурсивно удаляет пустые папки"""
        import os

        if not os.path.exists(dir_path):
            return

        # Проверяем, пуста ли папка (игнорируя системные файлы)
        items = os.listdir(dir_path)
        items = [item for item in items if not item.startswith('.') and item != 'Thumbs.db']

        if not items:
            try:
                os.rmdir(dir_path)
                # Рекурсивно проверяем родительскую папку
                parent_dir = os.path.dirname(dir_path)
                if 'media' in parent_dir and os.path.basename(parent_dir) != 'media':
                    self._remove_empty_dirs(parent_dir)
            except Exception:
                pass