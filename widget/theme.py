# widget/theme.py

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

DEFAULT_WIDGET_THEME = {
    'container': {
        'background_color': '#FFFFFF',
        'border_color': '#E0E0E0',
        'border_width': 1,
        'border_radius': 8,
        'text_color': '#1A1A1A',
    },
    'button': {
        'background_color': '#2F80ED',
        'background_hover_color': '#1C6DD0',
        'text_color': '#FFFFFF',
        'text_hover_color': '#FFFFFF',
        'border_color': '#2F80ED',
        'border_hover_color': '#1C6DD0',
        'border_width': 0,
        'border_radius': 8,
    },
    'text': {
        'color': '#1A1A1A',
    },
}

_HEX_COLOR_RE = re.compile(r'^#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$')
_WIDTH_KEYS = {'border_width'}
_RADIUS_KEYS = {'border_radius'}


def _validate_section(section_name, section, defaults):
    if not isinstance(section, dict):
        raise ValidationError(_('%(section)s: должен быть объектом (ключ-значение)') % {'section': section_name})

    unknown = set(section) - set(defaults)
    if unknown:
        raise ValidationError(
            _('%(section)s: неизвестные параметры оформления: %(keys)s')
            % {'section': section_name, 'keys': sorted(unknown)}
        )

    for key, value in section.items():
        if value is None:
            continue
        if key in _WIDTH_KEYS:
            if not isinstance(value, int) or isinstance(value, bool) or not (0 <= value <= 10):
                raise ValidationError(_('%(section)s.%(key)s: целое число от 0 до 10') % {'section': section_name, 'key': key})
        elif key in _RADIUS_KEYS:
            if not isinstance(value, int) or isinstance(value, bool) or not (0 <= value <= 100):
                raise ValidationError(_('%(section)s.%(key)s: целое число от 0 до 100') % {'section': section_name, 'key': key})
        elif key.endswith('_color') or key == 'color':
            if not isinstance(value, str) or not _HEX_COLOR_RE.match(value):
                raise ValidationError(_('%(section)s.%(key)s: ожидается hex-цвет вида #RRGGBB') % {'section': section_name, 'key': key})


def validate_widget_theme(theme):
    """Неизвестные разделы/ключи, hex-цвета не по формату, border_width/border_radius вне диапазона → ValidationError."""
    if not isinstance(theme, dict):
        raise ValidationError(_('Оформление должно быть объектом (ключ-значение)'))

    unknown = set(theme) - set(DEFAULT_WIDGET_THEME)
    if unknown:
        raise ValidationError(_('Неизвестные разделы оформления: %(keys)s') % {'keys': sorted(unknown)})

    for section_name, section in theme.items():
        _validate_section(section_name, section, DEFAULT_WIDGET_THEME[section_name])

    return theme
