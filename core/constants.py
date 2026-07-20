# core/constants.py
"""
Общие справочники, используемые и Hotel, и Unit (переопределения на Unit
должны предлагать ровно тот же набор значений, что и поля отеля).
"""
from decimal import Decimal

DEFAULT_CURRENCY = 'RUB'

CURRENCY_CHOICES = [
    ('RUB', 'Российский рубль (₽)'),
]

# Минимальная сумма пополнения баланса — по валюте. Сейчас поддерживается
# только рубль, но структура (словарь по коду валюты) уже готова под
# добавление других валют без изменения кода, который её использует.
MIN_BALANCE_TOPUP_AMOUNT = {
    'RUB': Decimal('500'),
}

LANGUAGE_CHOICES = [
    ('ru', 'Русский'),
]

# Поля Hotel/Unit, которые при отсутствии собственного значения (None)
# наследуются от владельца (accounts.User) — единая точка правды на весь
# аккаунт, чтобы не дублировать одни и те же язык/часовой пояс/время
# заезда-выезда на каждом отеле/юните. Сам часовой пояс на отеле/юните
# по-прежнему можно переопределить (объекты владельца могут быть в разных
# регионах) — см. Hotel.get_effective()/Unit.get_effective().
INHERIT_FROM_OWNER_FIELDS = {'timezone', 'language', 'check_in_time', 'check_out_time'}

PROPERTY_TYPE_CHOICES = [
    ('hotel', 'Отель'),
    ('hostel', 'Хостел'),
    ('guesthouse', 'Гостевой дом'),
    ('apart-hotel', 'Апарт-отель'),
    ('other', 'Другое'),
]

DOCUMENT_TYPE_CHOICES = [
    ('passport_rf', 'Паспорт гражданина РФ'),
    ('foreign_passport_rf', 'Загранпаспорт РФ'),
    ('foreign_passport', 'Паспорт иностранного гражданина'),
    ('residence_permit', 'Вид на жительство (ВНЖ)'),
    ('temporary_residence_permit', 'Разрешение на временное проживание (РВП)'),
    ('birth_certificate', 'Свидетельство о рождении'),
    ('other', 'Иной документ'),
]

GENDER_CHOICES = [
    ('male', 'Мужской'),
    ('female', 'Женский'),
]

# Способ оплаты РУЧНОЙ брони при создании (bookings.serializers.BookingSerializer,
# widget.serializers.WidgetBookingPayRequestSerializer) — не путать с
# Payment.PAYMENT_TYPES (payments/models.py), у которого свой, более широкий
# набор значений (balance/subscription/manual и т.д.). Вынесено в общую
# константу, чтобы оба сериализатора ссылались на один и тот же набор (иначе
# drf-spectacular сочтёт их разными enum'ами с одинаковым именем поля).
BOOKING_PAYMENT_TYPE_CHOICES = [
    ('deposit', 'Предоплата'),
    ('full', 'Полная оплата'),
]
