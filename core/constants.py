# core/constants.py
"""
Общие справочники, используемые и Hotel, и Unit (переопределения на Unit
должны предлагать ровно тот же набор значений, что и поля отеля).
"""

CURRENCY_CHOICES = [
    ('RUB', 'Российский рубль (₽)'),
]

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
