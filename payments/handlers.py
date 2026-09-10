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
    Т-Банка, ЯВНО привязана к провайдеру "Т-Банк" через его handler_class
    (не откат по умолчанию для любого провайдера без своего обработчика —
    см. get_handler ниже). create_payment отдаёт ссылку на настоящую
    HTML-страницу (payments.views_public.TestPaymentPageView), которая
    показывает сумму и кнопку "Оплатить" — эмулирует хостинг-страницу
    провайдера с вводом платёжных данных, а не просто мгновенно помечает
    платёж оплаченным. Гость там же может "отказаться" от оплаты — платёж
    уходит в failed так же, как отказ на реальной странице эквайринга. См.
    TestPaymentPageView для того, что происходит по нажатию кнопок, и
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
        Нет реального внешнего провайдера, которому есть куда слать
        неподписанный статус — завершение платежа идёт синхронно через
        TestPaymentPageView.post() (нажатие "Оплатить"/"Ошибка при оплате"),
        которая сама вызывает apply_payment_status_update напрямую, без
        похода через POST /api/payments/webhook/<slug>/.

        РАНЬШЕ здесь принимался {"external_id": ..., "status": "paid"} без
        какой-либо проверки подлинности — т.к. external_id открыто
        возвращается клиенту в PaymentSerializer, это позволяло ЛЮБОМУ
        пользователю пометить оплаченным СВОЙ ЖЕ pending-платёж (подписку,
        сервисный сбор, пополнение баланса) без реальной оплаты, просто
        вызвав этот эндпоинт напрямую. Раз синхронного пути достаточно —
        реального публичного вебхука для этого обработчика попросту не
        должно существовать (тот же принцип, что и у BalanceHandler ниже).
        """
        raise NotImplementedError(
            'У тестового провайдера (Т-Банк, заглушка) нет вебхука — платёж завершается '
            'синхронно через страницу оплаты (TestPaymentPageView)'
        )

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


class TariffDebtHandler(PaymentHandler):
    """
    Тариф/автопродление "в долг" — копия BalanceHandler по механике:
    провайдер синтетический, никакого реального эквайринга, платёж считается
    оплаченным сразу (сама сумма при этом не списывается с баланса, а
    уходит в TariffDebt — см. Payment._accrue_tariff_debt и
    payments.services.create_subscription_payment).
    """

    def create_payment(self, payment):
        return {
            'external_id': f'tariff_debt_{uuid.uuid4().hex[:12]}',
            'payment_url': None,
            'external_status': 'paid',
        }

    def get_payment_status(self, external_id):
        return 'paid'

    def process_webhook(self, request):
        raise NotImplementedError('У оплаты тарифа в долг нет вебхука — платёж завершается синхронно')


def get_handler(provider):
    """
    Возвращает экземпляр обработчика для провайдера — по явно указанному
    provider.handler_class, никакого отката по умолчанию.

    РАНЬШЕ отсутствующий/битый handler_class молча откатывался на
    TestPaymentHandler (незащищённая заглушка без проверки подлинности
    вебхука) — это значило, что провайдер, для которого забыли/не успели
    написать реальный обработчик (или указали его с опечаткой), тихо начинал
    принимать поддельные "оплачено" от кого угодно, без единого предупреждения.
    Теперь это явная ошибка конфигурации — провайдер без корректного
    handler_class нельзя использовать для приёма платежей вовсе.
    """
    from django.core.exceptions import ImproperlyConfigured

    if not provider.handler_class:
        raise ImproperlyConfigured(
            f'У провайдера "{provider.name}" (id={provider.id}) не указан handler_class — '
            f'платежи через него принимать нельзя.'
        )
    try:
        module_path, class_name = provider.handler_class.rsplit('.', 1)
        module = importlib.import_module(module_path)
        handler_class = getattr(module, class_name)
    except (ImportError, AttributeError, ValueError) as e:
        raise ImproperlyConfigured(
            f'Провайдер "{provider.name}" (id={provider.id}) ссылается на несуществующий '
            f'handler_class "{provider.handler_class}": {e}'
        )
    return handler_class(provider)
