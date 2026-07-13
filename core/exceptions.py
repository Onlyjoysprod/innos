# core/exceptions.py

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.views import exception_handler as drf_exception_handler


def exception_handler(exc, context):
    """
    DRF по умолчанию не умеет превращать django.core.exceptions.ValidationError
    (которую кидает Model.full_clean()/clean(), например в uploads и bookings)
    в корректный 400 — такое исключение проваливается наружу как 500.
    Конвертируем его в rest_framework.exceptions.ValidationError перед тем,
    как передать в стандартный обработчик DRF.
    """
    if isinstance(exc, DjangoValidationError):
        try:
            detail = exc.message_dict
        except AttributeError:
            # Без словаря (например ValidationError('строка') в clean()) —
            # exc.messages плоский список; заворачиваем в {'detail': [...]},
            # чтобы ответ всегда был объектом, а не голым JSON-массивом.
            detail = {'detail': exc.messages}
        exc = DRFValidationError(detail)
    return drf_exception_handler(exc, context)
