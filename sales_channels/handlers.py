# sales_channels/handlers.py
"""
Диспетчер обработчиков каналов продаж — по образцу payments/handlers.py.
Реальные push_rates/process_webhook под конкретный канал (Яндекс.Путешествия
и т.п.) пишутся отдельно под их документацию, когда до неё дойдём — здесь
только каркас и тестовая заглушка, чтобы поток можно было проверить уже сейчас.
"""

import importlib


class ChannelHandler:
    """Базовый класс для обработчиков каналов продаж."""

    def __init__(self, connection):
        self.connection = connection

    def push_availability(self, mapping, start_date, end_date):
        """Отправляет доступность единицы в канал за период."""
        raise NotImplementedError

    def push_rates(self, mapping, start_date, end_date):
        """Отправляет цены единицы в канал за период."""
        raise NotImplementedError

    def process_webhook(self, request):
        """
        Обрабатывает вебхук канала (обычно — новая бронь от канала).
        Должен вернуть dict с данными, достаточными для создания Booking
        (unit, check_in, check_out, guests_count, контакты гостя).
        """
        raise NotImplementedError


class TestChannelHandler(ChannelHandler):
    """Заглушка для тестирования потока без реального канала."""

    def push_availability(self, mapping, start_date, end_date):
        return {'success': True}

    def push_rates(self, mapping, start_date, end_date):
        return {'success': True}

    def process_webhook(self, request):
        raise NotImplementedError(
            'У тестового канала нет реального формата вебхука — подключите настоящий канал'
        )


def get_handler(connection):
    """Возвращает экземпляр обработчика для подключения канала."""
    channel = connection.channel
    if not channel.handler_class:
        return TestChannelHandler(connection)
    try:
        module_path, class_name = channel.handler_class.rsplit('.', 1)
        module = importlib.import_module(module_path)
        handler_class = getattr(module, class_name)
        return handler_class(connection)
    except (ImportError, AttributeError):
        return TestChannelHandler(connection)
