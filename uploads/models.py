# uploads/models.py

import os
from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.db.models import Q
from PIL import Image, UnidentifiedImageError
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

    # Карта разрешённых расширений.
    # .svg сюда намеренно не входит: это XML и может содержать <script>,
    # хранить его как "изображение" и отдавать same-origin — риск stored XSS.
    ALLOWED_EXTENSIONS = {
        'image': ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'],
        'video': ['.mp4', '.webm', '.avi', '.mov', '.mkv', '.flv', '.wmv'],
        'document': ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt', '.rtf'],
        'audio': ['.mp3', '.wav', '.ogg', '.flac', '.aac'],
    }

    # Максимальный размер файла по типу медиа (в МБ)
    MAX_FILE_SIZE_MB = {
        'image': 5,
        'video': 200,
        'document': 20,
        'audio': 50,
    }

    # Лимиты количества — единый источник правды (используется моделью,
    # миксином загрузки и тестами), считаются отдельно для каждого
    # отеля/номера/апартаментов (не суммарно на пользователя).
    MAX_UPLOADS_PER_OBJECT = 10
    MAX_AVATAR_PER_USER = 1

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

            self._validate_file_size()
            self._validate_image_content()

        # Проверяем, что media_type соответствует объекту
        self._validate_media_type_for_parent()

        # Проверяем лимит количества файлов — отдельно для каждого
        # объекта (у одного отеля не влияет на лимит другого отеля и т.д.)
        self._validate_upload_count()

    def _validate_file_size(self):
        max_mb = self.MAX_FILE_SIZE_MB.get(self.media_type)
        if max_mb and self.file.size > max_mb * 1024 * 1024:
            raise ValidationError({
                'file': f'Максимальный размер файла для {self.get_media_type_display()} — {max_mb} МБ'
            })

    def _validate_image_content(self):
        """
        Проверка расширения по имени файла легко обходится переименованием
        (например, .html -> .jpg). Дополнительно проверяем, что содержимое
        файла реально декодируется как изображение (по сигнатуре, а не по
        расширению).
        """
        if self.media_type != 'image':
            return
        try:
            self.file.seek(0)
            Image.open(self.file).verify()
        except (UnidentifiedImageError, OSError, ValueError):
            raise ValidationError({'file': 'Файл повреждён или не является настоящим изображением'})
        finally:
            self.file.seek(0)

    def _validate_upload_count(self):
        if self.user_id:
            existing = self.user.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_AVATAR_PER_USER:
                raise ValidationError('У пользователя не может быть больше 1 аватара')
        elif self.hotel_id:
            existing = self.hotel.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(f'У отеля не может быть больше {self.MAX_UPLOADS_PER_OBJECT} файлов')
        elif self.room_id:
            existing = self.room.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(f'У номера не может быть больше {self.MAX_UPLOADS_PER_OBJECT} файлов')
        elif self.apartment_id:
            existing = self.apartment.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(f'У апартаментов не может быть больше {self.MAX_UPLOADS_PER_OBJECT} файлов')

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
        is_new = self.pk is None
        parent = self.user or self.hotel or self.room or self.apartment

        with transaction.atomic():
            if is_new and parent is not None:
                # Блокируем строку родителя на время проверки лимита и
                # вставки — иначе два параллельных запроса могут одновременно
                # пройти проверку count() в clean() и вместе превысить лимит.
                type(parent).objects.select_for_update().get(pk=parent.pk)

            self.full_clean()

            # Если это основное изображение, сбрасываем is_main у других
            if self.is_main and self.media_type == 'image':
                if self.hotel:
                    self.hotel.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
                elif self.room:
                    self.room.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
                elif self.apartment:
                    self.apartment.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)

            super().save(*args, **kwargs)

    # Удаление файла с диска (и пустых папок) выполняется в pre_delete-сигнале
    # (uploads/signals.py) — он, в отличие от переопределения delete() на
    # модели, срабатывает и при bulk-удалении (Upload.objects.filter(...).delete()),
    # и при каскадном удалении родителя (Hotel/Room/Apartment/User).