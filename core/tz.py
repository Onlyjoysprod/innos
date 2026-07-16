# core/tz.py

from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


def validate_timezone_name(value):
    """Валидатор для CharField, хранящего IANA-имя часового пояса."""
    if value not in available_timezones():
        raise ValidationError(_('Неизвестный часовой пояс: %(value)s') % {'value': value})


def combine_local(date_obj, time_obj, tz_name):
    """
    Собирает aware datetime из даты и времени в часовом поясе конкретного
    объекта размещения (отеля/единицы) — а не глобального TIME_ZONE или
    активного пояса текущего запроса. Один запрос (например, дашборд) может
    одновременно работать с объектами в разных часовых поясах, поэтому для
    любых пограничных проверок (наступило ли время выезда и т.п.) часовой
    пояс всегда нужно передавать явно, через unit.get_effective('timezone').
    """
    naive = datetime.combine(date_obj, time_obj)
    return naive.replace(tzinfo=ZoneInfo(tz_name))
