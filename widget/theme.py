# widget/theme.py

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

DEFAULT_WIDGET_THEME = {
    'border_radius': 8,
    'border_color': '#E0E0E0',
    'background_color': '#FFFFFF',
    'font_color': '#1A1A1A',
    'font_family': None,          # None = наследовать шрифт хост-страницы
    'button_color': '#2F80ED',
    'button_text_color': '#FFFFFF',
    'button_hover_color': '#1C6DD0',
    'accent_color': '#2F80ED',
}

_COLOR_KEYS = {key for key in DEFAULT_WIDGET_THEME if key.endswith('_color')}
_HEX_COLOR_RE = re.compile(r'^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$')


def validate_widget_theme(theme):
    """Неизвестные ключи, hex-цвета не по формату, border_radius вне 0-100 → ValidationError."""
    if not isinstance(theme, dict):
        raise ValidationError(_('Оформление должно быть объектом (ключ-значение)'))

    unknown = set(theme) - set(DEFAULT_WIDGET_THEME)
    if unknown:
        raise ValidationError(_('Неизвестные параметры оформления: %(keys)s') % {'keys': sorted(unknown)})

    for key, value in theme.items():
        if value is None:
            continue
        if key in _COLOR_KEYS:
            if not isinstance(value, str) or not _HEX_COLOR_RE.match(value):
                raise ValidationError(_('%(key)s: ожидается hex-цвет вида #RRGGBB') % {'key': key})
        elif key == 'border_radius':
            if not isinstance(value, int) or isinstance(value, bool) or not (0 <= value <= 100):
                raise ValidationError(_('border_radius: целое число от 0 до 100'))
        elif key == 'font_family':
            if not isinstance(value, str):
                raise ValidationError(_('font_family: строка'))

    return theme
