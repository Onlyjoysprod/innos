# payments/webhooks.py

import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.core.exceptions import ObjectDoesNotExist
from .models import Payment, PaymentProvider
from .handlers import get_handler


@csrf_exempt
@require_POST
def payment_webhook(request, provider_slug):
    """
    Вебхук для провайдера с указанным slug.
    Для тестового провайдера ожидает JSON:
    {
        "external_id": "test_abc123",
        "status": "paid"
    }
    """
    provider = PaymentProvider.objects.filter(slug=provider_slug, is_active=True).first()
    if not provider:
        return JsonResponse({'error': 'Provider not found'}, status=404)

    handler = get_handler(provider)
    try:
        # Обработчик парсит запрос и возвращает dict с external_id и статусом
        result = handler.process_webhook(request)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)

    external_id = result.get('external_id')
    status = result.get('status')

    if not external_id or not status:
        return JsonResponse({'error': 'Missing external_id or status'}, status=400)

    try:
        payment = Payment.objects.get(external_id=external_id)
    except ObjectDoesNotExist:
        return JsonResponse({'error': 'Payment not found'}, status=404)

    # Обновляем статус
    payment.external_status = status
    if status == 'paid':
        payment.mark_as_paid()  # вызовет смену статуса и обновление баланса/бронирования
    elif status in ['failed', 'canceled']:
        payment.status = status
        payment.save()
        # Бронь ждала именно этого платежа (awaiting_payment) — раз он не
        # прошёл, освобождаем даты сразу, не дожидаясь TTL
        # (expire_unpaid_bookings). Если бронь уже не в awaiting_payment
        # (например, подтвердилась другим платежом) — не трогаем.
        if payment.booking_id and payment.booking.status == 'awaiting_payment':
            from bookings.services import cancel_booking
            from bookings.notifications import notify_guest_booking_payment_failed
            cancel_booking(payment.booking, reason='payment_failed')
            notify_guest_booking_payment_failed(payment.booking)
    elif status == 'refunded':
        payment.status = status
        payment.save()
    else:
        # Если статус неизвестный, просто сохраняем external_status
        payment.save()

    return JsonResponse({'status': 'ok'})