# core/validators.py

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

_PHONE_ALLOWED_CHARS_RE = re.compile(r'^\+?[\d\s().-]+$')


def validate_phone(value):
    """
    Мягкая международная проверка номера телефона — не привязана к формату
    конкретной страны (гости/владельцы бывают из разных стран). Разрешены
    цифры, пробелы, скобки, точки, дефисы и один необязательный '+' в
    начале; итоговое количество цифр (без учёта форматирующих символов)
    должно быть в диапазоне 7-15 (по E.164 — максимум 15, 7 — минимальный
    разумный номер с учётом кода страны).
    """
    if not value or not _PHONE_ALLOWED_CHARS_RE.match(value):
        raise ValidationError(
            _('Номер телефона может содержать только цифры, пробелы, скобки, точки, дефисы и "+" в начале')
        )
    digits = re.sub(r'\D', '', value)
    if not (7 <= len(digits) <= 15):
        raise ValidationError(_('Номер телефона должен содержать от 7 до 15 цифр'))
