# core/utils.py

from django.conf import settings


def absolute_media_url(file_field):
    """
    Абсолютный URL медиафайла (BASE_URL + относительный путь) — чтобы фронт
    получал ссылку, готовую к использованию, без своей склейки хоста.
    Не требует request в контексте сериализатора (BASE_URL — обычная настройка).
    """
    if not file_field:
        return None
    return f'{settings.BASE_URL}{file_field.url}'
