# uploads/utils.py

import os
import re
from django.utils.timezone import now


def get_upload_path(instance, filename):
    """
    Генерирует путь для сохранения файла
    Формат: users/{user_id}/{type}/{object_id}/{filename}
    """
    # Определяем владельца и тип объекта
    if instance.user_id:
        user_id = instance.user_id
        object_type = 'avatars'
        object_id = instance.user_id
    elif instance.hotel_id:
        user_id = instance.hotel.user_id
        object_type = 'hotels'
        object_id = instance.hotel_id
    elif instance.unit_id:
        # Unit.user — свойство (не поле), т.к. владелец достижим либо через
        # hotel, либо напрямую (owner) — нет единого user_id для shortcut'а.
        owner = instance.unit.user
        user_id = owner.id if owner else 0
        object_type = 'units'
        object_id = instance.unit_id
    elif instance.category_id:
        user_id = instance.category.hotel.user_id
        object_type = 'unit_categories'
        object_id = instance.category_id
    else:
        user_id = 0
        object_type = 'unknown'
        object_id = 0

    # Получаем расширение файла
    ext = filename.split('.')[-1] if '.' in filename else ''
    name = filename.split('.')[0] if '.' in filename else filename

    # Очищаем имя файла от спецсимволов
    clean_name = re.sub(r'[^a-zA-Z0-9а-яА-Я\-_]', '_', name)

    # Формируем путь
    return os.path.join(
        'users',
        str(user_id),
        object_type,
        str(object_id),
        f"{clean_name}_{now().strftime('%Y%m%d_%H%M%S')}.{ext}"
    )