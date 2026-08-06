# payments/views_public.py
"""
Публичная (не-API) HTML-страница тестового платёжного провайдера
(payments.handlers.TestPaymentHandler) — эмулирует хостинг-страницу
реального эквайринга (например, будущего Т-Банка): показывает сумму и
"принимает" оплату по нажатию кнопки.

Никуда не редиректит гостя обратно — виджет встраивается на произвольные
сторонние сайты (my-hotel.ru и т.п.), а платёжная страница провайдера
принципиально не может об этом знать и не может быть встроена во фрейм
внутри виджета (реальные банковские страницы отдаются с X-Frame-Options —
их нельзя показать в iframe, только отдельным окном/вкладкой поверх сайта).
Эта страница просто показывает итог ("оплачено"/"отклонено") и предлагает
закрыть вкладку. Виджет в своей вкладке узнаёт результат самостоятельно —
поллингом статуса брони (GET /api/widget/{widget_key}/bookings/{id}/?token=,
см. widget.views.WidgetBookingPayView), а не за счёт этой страницы.

Не часть /api/ — обычная Django-страница с формой (открывается прямым
переходом браузера, не через fetch/AJAX виджета), поэтому здесь работает
стандартная сессионная CSRF-защита Django, а не DRF-аутентификация.
Доступ не требует авторизации — "секретом" служит сам external_id в URL,
как и у реальных провайдеров.
"""
from django.shortcuts import get_object_or_404, render
from django.views import View

from .models import Payment


class TestPaymentPageView(View):
    """
    GET  — показывает форму "оплаты" (сумма + кнопки "Оплатить"/"Ошибка
           при оплате") либо, если платёж уже завершён/просрочен (повторный
           переход по ссылке, истёк payment_link_ttl_minutes), — итоговое
           состояние.
    POST — эмулирует ответ банка: action=pay помечает платёж оплаченным
           (через apply_payment_status_update — та же логика, что и у
           настоящего вебхука провайдера), любое другое значение action —
           отказ (failed). Дальше просто рендерит итоговое состояние на
           этой же странице.
    """

    def get(self, request, external_id):
        payment = get_object_or_404(Payment, external_id=external_id)
        return render(request, 'payments/test_pay.html', self._context(payment))

    def post(self, request, external_id):
        payment = get_object_or_404(Payment, external_id=external_id)

        # Платёж уже не created/pending — либо повторный сабмит той же
        # формы (двойной клик), либо его успела забрать expire_unpaid_bookings
        # пока гость медлил на странице. В обоих случаях статус не трогаем,
        # просто показываем уже сохранённый результат.
        if payment.status in ('created', 'pending'):
            from .services import apply_payment_status_update
            new_status = 'paid' if request.POST.get('action') == 'pay' else 'failed'
            apply_payment_status_update(payment, new_status)

        return render(request, 'payments/test_pay.html', self._context(payment))

    def _context(self, payment):
        return {'payment': payment, 'booking': payment.booking}
