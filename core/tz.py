# core/tz.py

from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from django.core.exceptions import ValidationError
from django.utils import timezone as django_timezone
from django.utils.translation import gettext_lazy as _


def validate_timezone_name(value):
    """Валидатор для CharField, хранящего IANA-имя часового пояса."""
    if value not in available_timezones():
        raise ValidationError(_('Неизвестный часовой пояс: %(value)s') % {'value': value})


def local_today(tz_name):
    """
    Текущая календарная дата в конкретном часовом поясе — обратная операция
    к combine_local (там date+time+tz → aware datetime, здесь aware "сейчас"
    → локальная дата). Нужна для любых проверок вида "уже наступила ли дата
    X", где X привязан к конкретному объекту размещения (заезд/выезд, окно
    автовозврата и т.п.) — django.utils.timezone.now().date() для этого не
    годится: при USE_TZ=True он отдаёт дату в UTC, а не в TIME_ZONE и уж
    точно не в часовом поясе конкретного отеля/единицы (см.
    Hotel.get_effective('timezone')/Unit.get_effective('timezone') —
    объекты одного владельца физически могут быть в разных поясах, Россия
    покрывает 11 часовых зон).
    """
    return django_timezone.now().astimezone(ZoneInfo(tz_name)).date()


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
