# payments/handlers.py

import uuid
from django.urls import reverse
from django.utils import timezone
from django.conf import settings
import importlib


class PaymentHandler:
    """Базовый класс для обработчиков платежей."""

    def __init__(self, provider):
        self.provider = provider

    def create_payment(self, payment):
        """
        Создаёт платёж у провайдера.
        Должен вернуть dict с ключами:
            external_id (str)
            payment_url (str) – ссылка для оплаты
            external_status (str) – начальный статус
        """
        raise NotImplementedError

    def get_payment_status(self, external_id):
        """Возвращает статус платежа у провайдера."""
        raise NotImplementedError

    def process_webhook(self, request):
        """Обрабатывает вебхук и возвращает обновлённые данные."""
        raise NotImplementedError

    def refund_payment(self, payment):
        """Запрашивает возврат у провайдера. Должен вернуть dict с ключом success (bool)."""
        raise NotImplementedError


class TestPaymentHandler(PaymentHandler):
    """
    Имитационный обработчик — заглушка на месте будущего реального эквайринга
    (Т-Банк и т.п.). create_payment отдаёт ссылку на настоящую HTML-страницу
    (payments.views_public.TestPaymentPageView), которая показывает сумму и
    кнопку "Оплатить" — эмулирует хостинг-страницу провайдера с вводом
    платёжных данных, а не просто мгновенно помечает платёж оплаченным.
    Гость там же может "отказаться" от оплаты — платёж уходит в failed так
    же, как отказ на реальной странице эквайринга. См. TestPaymentPageView
    для того, что происходит по нажатию кнопок, и
    payments.services.apply_payment_status_update для общей с вебхуком логики.
    """

    def create_payment(self, payment):
        # Генерируем фиктивный external_id — он же служит "токеном доступа"
        # к странице оплаты (как у реальных провайдеров, ссылка сама по себе
        # секрет, отдельной авторизации не требует).
        external_id = f"test_{uuid.uuid4().hex[:12]}"
        payment_url = f"{settings.BASE_URL}{reverse('test-payment-page', args=[external_id])}"

        return {
            'external_id': external_id,
            'payment_url': payment_url,
            'external_status': 'pending',
        }

    def get_payment_status(self, external_id):
        # В тестовом режиме всегда возвращаем 'pending' или 'paid' по желанию
        # Можно хранить статус в памяти (словаре) для демонстрации
        # Но в реальности статус будет браться из БД.
        return 'pending'

    def process_webhook(self, request):
        """
        Ожидает POST с JSON:
        {
            "external_id": "test_abc123",
            "status": "paid"   # или failed, canceled
        }
        """
        import json
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            raise ValueError("Invalid JSON")

        external_id = data.get('external_id')
        status = data.get('status')

        if not external_id or not status:
            raise ValueError("Missing external_id or status")

        return {
            'external_id': external_id,
            'status': status,
        }

    def refund_payment(self, payment):
        # Имитация: всегда успешно, как и остальные методы этого хендлера.
        return {'success': True}


class BalanceHandler(PaymentHandler):
    """
    Оплата с баланса пользователя. К моменту вызова наличие достаточной
    суммы уже проверено в payments.services.create_subscription_payment,
    поэтому реального внешнего провайдера не требуется — платёж считается
    оплаченным сразу же, без ссылки на оплату и без вебхука.
    """

    def create_payment(self, payment):
        return {
            'external_id': f'balance_{uuid.uuid4().hex[:12]}',
            'payment_url': None,
            'external_status': 'paid',
        }

    def get_payment_status(self, external_id):
        return 'paid'

    def process_webhook(self, request):
        raise NotImplementedError('У оплаты с баланса нет вебхука — платёж завершается синхронно')


def get_handler(provider):
    """Возвращает экземпляр обработчика для провайдера."""
    if not provider.handler_class:
        return TestPaymentHandler(provider)
    try:
        module_path, class_name = provider.handler_class.rsplit('.', 1)
        module = importlib.import_module(module_path)
        handler_class = getattr(module, class_name)
        return handler_class(provider)
    except (ImportError, AttributeError):
        # Если класс не найден, используем тестовый обработчик
        return TestPaymentHandler(provider)
