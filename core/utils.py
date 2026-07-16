# core/utils.py

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


def absolute_media_url(file_field):
    """
    Абсолютный URL медиафайла (BASE_URL + относительный путь) — чтобы фронт
    получал ссылку, готовую к использованию, без своей склейки хоста.
    Не требует request в контексте сериализатора (BASE_URL — обычная настройка).
    """
    if not file_field:
        return None
    return f'{settings.BASE_URL}{file_field.url}'


def validate_child_age_settings(age_from, age_to):
    """
    Общая валидация для child_price_age_from/child_price_age_to на всех 4
    уровнях цепочки наследования (User/Hotel/UnitCategory/Unit) — см.
    bookings.utils.get_effective_child_settings. Единый диапазон "детской
    цены": возраст младше age_from — бесплатно, age_from..age_to (включительно) —
    по детской цене, старше age_to — как взрослый. Чтобы отключить бесплатное
    размещение, укажите age_from=0. Проверяется только когда уровень явно
    настроен (хотя бы одно из полей задано) — иначе оба поля просто
    наследуются с родительского уровня и валидировать нечего.
    """
    if age_from is None and age_to is None:
        return
    if (age_from is None) != (age_to is None):
        raise ValidationError(
            _('child_price_age_from и child_price_age_to — оба или ни одного')
        )
    if age_from > age_to:
        raise ValidationError(_('child_price_age_from не может быть больше child_price_age_to'))
