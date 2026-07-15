# core/utils.py

from django.conf import settings
from django.core.exceptions import ValidationError


def absolute_media_url(file_field):
    """
    Абсолютный URL медиафайла (BASE_URL + относительный путь) — чтобы фронт
    получал ссылку, готовую к использованию, без своей склейки хоста.
    Не требует request в контексте сериализатора (BASE_URL — обычная настройка).
    """
    if not file_field:
        return None
    return f'{settings.BASE_URL}{file_field.url}'


def validate_child_age_settings(free_limit, age_from, age_to):
    """
    Общая валидация для child_free_age_limit/child_price_age_from/child_price_age_to
    на всех 4 уровнях цепочки наследования (User/Hotel/UnitCategory/Unit) —
    см. bookings.utils.get_effective_child_settings. Проверяется только когда
    уровень явно настроен (free_limit is not None) — иначе поля просто
    наследуются с родительского уровня и валидировать нечего.
    """
    if free_limit is None:
        return
    if (age_from is None) != (age_to is None):
        raise ValidationError(
            'child_price_age_from и child_price_age_to — оба или ни одного'
        )
    if age_from is not None and age_from > age_to:
        raise ValidationError('child_price_age_from не может быть больше child_price_age_to')
