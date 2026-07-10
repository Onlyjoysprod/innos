# widget/throttles.py

from rest_framework.throttling import AnonRateThrottle


class WidgetBookingThrottle(AnonRateThrottle):
    """
    Публичная форма бронирования без авторизации иначе уязвима к спаму
    броней — отдельный, более строгий scope, чем общий anon-троттлинг.
    """
    scope = 'widget_booking'
