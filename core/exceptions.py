# core/exceptions.py

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError, Throttled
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

    response = drf_exception_handler(exc, context)

    # Throttled уже кладёт секунды ожидания в заголовок Retry-After (см.
    # rest_framework.views.exception_handler) — дублируем тем же значением
    # в теле ответа как retry_after, чтобы фронт мог программно показать
    # таймер без парсинга заголовков/текста. Действует на ЛЮБОЙ throttle во
    # всём проекте (общий anon/user rate limit и все именные ResendConfirmationThrottle
    # и т.п.), не только на конкретный эндпоинт.
    if isinstance(exc, Throttled) and response is not None and exc.wait is not None:
        response.data['retry_after'] = int(exc.wait)

    return response
