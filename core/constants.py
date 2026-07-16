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

PROPERTY_TYPE_CHOICES = [
    ('hotel', 'Отель'),
    ('hostel', 'Хостел'),
    ('guesthouse', 'Гостевой дом'),
    ('apart-hotel', 'Апарт-отель'),
    ('other', 'Другое'),
]

DOCUMENT_TYPE_CHOICES = [
    ('passport', 'Паспорт'),
    ('birth_certificate', 'Свидетельство о рождении'),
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
