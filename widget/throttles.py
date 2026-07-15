# widget/throttles.py

from rest_framework.throttling import AnonRateThrottle


class WidgetBookingThrottle(AnonRateThrottle):
    """
    Публичная форма бронирования без авторизации иначе уязвима к спаму
    броней — отдельный, более строгий scope, чем общий anon-троттлинг.
    """
    scope = 'widget_booking'


class WidgetKeyRateThrottle(AnonRateThrottle):
    """
    Лимит суммарно по widget_key (не по IP) — widget_key виден в исходнике
    HTML любого встраивающего сайта, поэтому его легко скопировать и
    дёргать API с разных IP в обход WidgetBookingThrottle.
    """
    scope = 'widget_booking_per_key'

    def get_cache_key(self, request, view):
        widget_key = view.kwargs.get('widget_key')
        if not widget_key:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': widget_key}
