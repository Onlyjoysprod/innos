# images/models.py

from django.db import models
from django.core.exceptions import ValidationError
from django.db.models import Q


class Image(models.Model):
    """
    Универсальная модель для хранения фотографий
    """
    # Связь с родительским объектом
    hotel = models.ForeignKey(
        'hotels.Hotel',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='images',
        verbose_name='Отель'
    )
    room = models.ForeignKey(
        'hotels.Room',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='images',
        verbose_name='Номер'
    )
    apartment = models.ForeignKey(
        'apartments.Apartment',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='images',
        verbose_name='Апартаменты'
    )

    # Основные поля
    image = models.ImageField(
        upload_to='images/%Y/%m/%d/',
        verbose_name='Изображение'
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

    class Meta:
        db_table = 'images'
        verbose_name = 'Изображение'
        verbose_name_plural = 'Изображения'
        ordering = ['order', 'created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                        Q(hotel__isnull=False) |
                        Q(room__isnull=False) |
                        Q(apartment__isnull=False)
                ),
                name='image_has_parent'
            ),
        ]

    def __str__(self):
        parent = self.hotel or self.room or self.apartment
        return f"Изображение для {parent}" if parent else f"Изображение #{self.id}"

    def clean(self):
        """
        Валидация на уровне модели
        """
        # 1. Проверка: изображение должно быть привязано к чему-то одному
        count = sum([
            bool(self.hotel_id),
            bool(self.room_id),
            bool(self.apartment_id)
        ])
        if count == 0:
            raise ValidationError('Изображение должно быть привязано к отелю, номеру или апартаментам')
        if count > 1:
            raise ValidationError('Изображение может быть привязано только к одному объекту')

    def save(self, *args, **kwargs):
        self.full_clean()

        # 2. Проверка на количество изображений (максимум 10)
        MAX_IMAGES = 10
        if self.hotel:
            if self.hotel.images.count() >= MAX_IMAGES:
                raise ValidationError(f'У отеля не может быть больше {MAX_IMAGES} изображений')
        elif self.room:
            if self.room.images.count() >= MAX_IMAGES:
                raise ValidationError(f'У номера не может быть больше {MAX_IMAGES} изображений')
        elif self.apartment:
            if self.apartment.images.count() >= MAX_IMAGES:
                raise ValidationError(f'У апартаментов не может быть больше {MAX_IMAGES} изображений')

        # 3. Если это основное изображение, сбрасываем is_main у других
        if self.is_main:
            if self.hotel:
                self.hotel.images.exclude(id=self.id).update(is_main=False)
            elif self.room:
                self.room.images.exclude(id=self.id).update(is_main=False)
            elif self.apartment:
                self.apartment.images.exclude(id=self.id).update(is_main=False)

        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """
        При удалении изображения удаляем файл с диска
        """
        # Удаляем файл изображения
        if self.image:
            try:
                self.image.delete(save=False)
            except Exception:
                pass
        super().delete(*args, **kwargs)