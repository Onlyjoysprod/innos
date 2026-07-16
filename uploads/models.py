# uploads/models.py

import os
from io import BytesIO
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django.db.models import Q
from PIL import Image, ImageOps, UnidentifiedImageError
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
    unit = models.ForeignKey(
        'units.Unit',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Бронируемая единица'
    )
    category = models.ForeignKey(
        'units.UnitCategory',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='uploads',
        verbose_name='Категория единиц'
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
    is_logo = models.BooleanField(
        default=False,
        verbose_name='Логотип',
        help_text='Только для отеля или самостоятельной единицы — максимум один на объект'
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
    # отеля/единицы/категории (не суммарно на пользователя).
    MAX_UPLOADS_PER_OBJECT = 10
    MAX_AVATAR_PER_USER = 1
    MAX_LOGO_PER_OBJECT = 1

    # Пережатие изображений при загрузке — не хранить "как есть" то, что
    # прислали из телефона/камеры (может быть 10+ МБ на файл).
    MAX_IMAGE_DIMENSION = 2000
    IMAGE_WEBP_QUALITY = 82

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
                        Q(unit__isnull=False) |
                        Q(category__isnull=False)
                ),
                name='upload_has_parent'
            ),
        ]

    def __str__(self):
        parent = self.user or self.hotel or self.unit or self.category
        return f"Загрузка для {parent}" if parent else f"Загрузка #{self.id}"

    def clean(self):
        """Проверка: загрузка должна быть привязана к чему-то одному"""
        count = sum([
            bool(self.user_id),
            bool(self.hotel_id),
            bool(self.unit_id),
            bool(self.category_id)
        ])
        if count == 0:
            raise ValidationError(_('Загрузка должна быть привязана к пользователю, отелю, единице или категории'))
        if count > 1:
            raise ValidationError(_('Загрузка может быть привязана только к одному объекту'))

        self._validate_logo()

        # Проверяем расширение файла
        if self.file:
            ext = os.path.splitext(self.file.name)[1].lower()
            allowed = self.ALLOWED_EXTENSIONS.get(self.media_type, [])

            if ext not in allowed:
                raise ValidationError({
                    'file': _('Недопустимый тип файла для %(media_type)s. Разрешены: %(allowed)s') % {
                        'media_type': self.get_media_type_display(), 'allowed': ", ".join(allowed),
                    }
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
                'file': _('Максимальный размер файла для %(media_type)s — %(max_mb)s МБ') % {
                    'media_type': self.get_media_type_display(), 'max_mb': max_mb,
                }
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
            raise ValidationError({'file': _('Файл повреждён или не является настоящим изображением')})
        finally:
            self.file.seek(0)

    def _optimize_image(self):
        """
        Перекодирует загруженное изображение в WebP и уменьшает его, если
        сторона больше MAX_IMAGE_DIMENSION — вызывается уже после успешной
        валидации (self.file гарантированно настоящее изображение).
        Анимированные GIF/WebP не трогаем — однокадровая конвертация
        сломала бы анимацию, а полноценный многокадровый пересчёт сложнее,
        чем оправдано для фото отелей/юнитов.
        """
        if self.media_type != 'image':
            return

        # _committed=True значит файл уже сохранён в сторадж и в этом save()
        # заново не передавался (например, PATCH одного alt_text/order) —
        # не перекодируем повторно уже пережатый файл, иначе каждое такое
        # сохранение понемногу теряло бы качество (повторное сжатие WebP).
        if getattr(self.file, '_committed', True):
            return

        self.file.seek(0)
        image = Image.open(self.file)
        if getattr(image, 'is_animated', False):
            self.file.seek(0)
            return

        # EXIF-ориентация (фото с телефona часто хранят поворот только в
        # метаданных) — применяем перед пересохранением, иначе после
        # конвертации в WebP ориентация потеряется и фото ляжет "на бок".
        image = ImageOps.exif_transpose(image)

        if image.mode not in ('RGB', 'RGBA'):
            image = image.convert('RGBA' if 'A' in image.getbands() else 'RGB')

        if image.width > self.MAX_IMAGE_DIMENSION or image.height > self.MAX_IMAGE_DIMENSION:
            image.thumbnail((self.MAX_IMAGE_DIMENSION, self.MAX_IMAGE_DIMENSION), Image.LANCZOS)

        buffer = BytesIO()
        image.save(buffer, format='WEBP', quality=self.IMAGE_WEBP_QUALITY)
        buffer.seek(0)

        new_name = f'{os.path.splitext(os.path.basename(self.file.name))[0]}.webp'
        self.file = ContentFile(buffer.read(), name=new_name)

    def _validate_upload_count(self):
        if self.user_id:
            existing = self.user.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_AVATAR_PER_USER:
                raise ValidationError(_('У пользователя не может быть больше 1 аватара'))
        elif self.hotel_id:
            existing = self.hotel.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(
                    _('У отеля не может быть больше %(max)s файлов') % {'max': self.MAX_UPLOADS_PER_OBJECT}
                )
        elif self.unit_id:
            existing = self.unit.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(
                    _('У единицы не может быть больше %(max)s файлов') % {'max': self.MAX_UPLOADS_PER_OBJECT}
                )
        elif self.category_id:
            existing = self.category.uploads.exclude(pk=self.pk).count()
            if existing >= self.MAX_UPLOADS_PER_OBJECT:
                raise ValidationError(
                    _('У категории не может быть больше %(max)s файлов') % {'max': self.MAX_UPLOADS_PER_OBJECT}
                )

    def _validate_logo(self):
        """
        Логотип имеет смысл только для отеля целиком или для самостоятельной
        единицы (у неё нет отеля, которому мог бы принадлежать логотип) —
        не для категории и не для единицы, привязанной к отелю.
        """
        if not self.is_logo:
            return
        if self.user_id:
            raise ValidationError({'is_logo': _('Логотип нельзя привязать к пользователю — это поле для аватара')})
        if self.category_id:
            raise ValidationError({'is_logo': _('Логотип нельзя привязать к категории')})
        if self.unit_id and self.unit.hotel_id:
            raise ValidationError({
                'is_logo': _('Логотип нельзя привязать к единице отеля — он задаётся на самом отеле')
            })

        owner_qs = self.hotel.uploads if self.hotel_id else self.unit.uploads
        existing = owner_qs.filter(is_logo=True).exclude(pk=self.pk).count()
        if existing >= self.MAX_LOGO_PER_OBJECT:
            raise ValidationError({
                'is_logo': _('Может быть только %(max)s логотип на объект') % {'max': self.MAX_LOGO_PER_OBJECT}
            })

    def _validate_media_type_for_parent(self):
        """
        Проверяет, разрешён ли тип медиа для родительского объекта.
        """
        if self.user:
            # Аватар: только изображения
            if self.media_type != 'image':
                raise ValidationError({
                    'media_type': _('Для аватара разрешены только изображения')
                })
        elif self.hotel:
            # Отель: только изображения
            if self.media_type != 'image':
                raise ValidationError({
                    'media_type': _('Для отелей разрешены только изображения')
                })
        elif self.unit:
            # Бронируемая единица: изображения, видео, документы
            if self.media_type not in ['image', 'video', 'document']:
                raise ValidationError({
                    'media_type': _('Для бронируемых единиц разрешены изображения, видео и документы')
                })
        elif self.category:
            # Категория единиц: изображения и видео
            if self.media_type not in ['image', 'video']:
                raise ValidationError({
                    'media_type': _('Для категорий разрешены изображения и видео')
                })

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        parent = self.user or self.hotel or self.unit or self.category

        with transaction.atomic():
            if is_new and parent is not None:
                # Блокируем строку родителя на время проверки лимита и
                # вставки — иначе два параллельных запроса могут одновременно
                # пройти проверку count() в clean() и вместе превысить лимит.
                type(parent).objects.select_for_update().get(pk=parent.pk)

            self.full_clean()
            self._optimize_image()

            # Если это основное изображение, сбрасываем is_main у других
            if self.is_main and self.media_type == 'image':
                if self.hotel:
                    self.hotel.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
                elif self.unit:
                    self.unit.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)
                elif self.category:
                    self.category.uploads.filter(media_type='image').exclude(id=self.id).update(is_main=False)

            super().save(*args, **kwargs)

    # Удаление файла с диска (и пустых папок) выполняется в pre_delete-сигнале
    # (uploads/signals.py) — он, в отличие от переопределения delete() на
    # модели, срабатывает и при bulk-удалении (Upload.objects.filter(...).delete()),
    # и при каскадном удалении родителя (Hotel/Unit/UnitCategory/User).