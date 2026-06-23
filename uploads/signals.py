# uploads/signals.py

import os
from django.db.models.signals import pre_save, pre_delete
from django.dispatch import receiver
from django.core.exceptions import ValidationError
from .models import Upload


@receiver(pre_save, sender=Upload)
def validate_upload_count(sender, instance, **kwargs):
    """Проверяет количество загрузок перед сохранением (максимум 10)"""
    MAX_UPLOADS = 10

    if instance.hotel:
        count = instance.hotel.uploads.count()
        if instance.pk:
            count -= 1
        if count >= MAX_UPLOADS:
            raise ValidationError(f'У отеля не может быть больше {MAX_UPLOADS} файлов')
    elif instance.room:
        count = instance.room.uploads.count()
        if instance.pk:
            count -= 1
        if count >= MAX_UPLOADS:
            raise ValidationError(f'У номера не может быть больше {MAX_UPLOADS} файлов')
    elif instance.apartment:
        count = instance.apartment.uploads.count()
        if instance.pk:
            count -= 1
        if count >= MAX_UPLOADS:
            raise ValidationError(f'У апартаментов не может быть больше {MAX_UPLOADS} файлов')


@receiver(pre_delete, sender=Upload)
def delete_upload_file_on_delete(sender, instance, **kwargs):
    """Удаляет файл при удалении записи из БД"""
    if instance.file:
        try:
            if os.path.isfile(instance.file.path):
                os.remove(instance.file.path)
        except Exception:
            pass