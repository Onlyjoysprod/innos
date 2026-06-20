# images/signals.py

from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.core.exceptions import ValidationError
from .models import Image


@receiver(pre_save, sender=Image)
def validate_image_count(sender, instance, **kwargs):
    """
    Проверяет количество изображений перед сохранением
    """
    MAX_IMAGES = 10

    if instance.hotel:
        count = instance.hotel.images.count()
        if instance.pk:
            count -= 1
        if count >= MAX_IMAGES:
            raise ValidationError(f'У отеля не может быть больше {MAX_IMAGES} изображений')
    elif instance.room:
        count = instance.room.images.count()
        if instance.pk:
            count -= 1
        if count >= MAX_IMAGES:
            raise ValidationError(f'У номера не может быть больше {MAX_IMAGES} изображений')
    elif instance.apartment:
        count = instance.apartment.images.count()
        if instance.pk:
            count -= 1
        if count >= MAX_IMAGES:
            raise ValidationError(f'У апартаментов не может быть больше {MAX_IMAGES} изображений')