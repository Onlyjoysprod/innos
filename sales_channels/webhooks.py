# sales_channels/webhooks.py

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from bookings.models import Guest, Booking, BookingGuest
from bookings.utils import is_available_for_dates
from .models import SalesChannel, ChannelConnection, UnitChannelMapping
from .handlers import get_handler


@csrf_exempt
@require_POST
def channel_webhook(request, channel_slug, webhook_secret):
    """
    Вебхук канала продаж — приём новой брони. Находит подключение по slug
    канала и ChannelConnection.webhook_secret (НЕ User.public_key — тот
    встроен в публичный скрипт виджета бронирования и не секрет по дизайну;
    webhook_secret генерируется отдельно на каждое подключение и сообщается
    только настоящему каналу при настройке его исходящего вебхука, см.
    ChannelConnectionSerializer.webhook_url). Дальше формат запроса
    разбирает handler конкретного канала (process_webhook — реализация
    ОБЯЗАНА сама проверить подлинность запроса, например подпись/токен
    конкретного канала, ДО того как вернуть распарсенные данные, см.
    ChannelHandler.process_webhook), а сама эта функция уже универсально
    создаёт Booking(source='channel') по нормализованному результату.

    Ожидаемый результат handler.process_webhook(request):
        {'external_unit_id', 'check_in', 'check_out', 'guests_count',
         'total_price', 'first_name', 'last_name', 'email', 'phone'}
    """
    channel = SalesChannel.objects.filter(slug=channel_slug, is_active=True).first()
    if not channel:
        return JsonResponse({'error': 'Channel not found'}, status=404)

    connection = ChannelConnection.objects.filter(
        channel=channel, webhook_secret=webhook_secret, is_active=True
    ).first()
    if not connection:
        return JsonResponse({'error': 'Connection not found'}, status=404)

    handler = get_handler(connection)
    try:
        result = handler.process_webhook(request)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)

    mapping = UnitChannelMapping.objects.filter(
        connection=connection, external_unit_id=result.get('external_unit_id'), is_active=True
    ).first()
    if not mapping:
        return JsonResponse({'error': 'Unit mapping not found'}, status=404)

    # Канал — не единственный источник броней на этот юнит (тот же номер
    # может параллельно продаваться напрямую/через виджет/другой канал) —
    # без этой проверки вебхук создавал бы Booking(status='confirmed')
    # безусловно, включая поверх уже занятых дат.
    if not is_available_for_dates(mapping.unit, result['check_in'], result['check_out']):
        return JsonResponse({'error': 'Unit not available for these dates'}, status=409)

    guest = Guest.objects.create(
        created_by=connection.user,
        first_name=result.get('first_name', ''),
        last_name=result.get('last_name', ''),
        email=result.get('email', ''),
        phone=result.get('phone', ''),
    )
    # is_manual=True — цена брони с канала не обязана совпадать ни с одним
    # из наших тарифов (RatePlan), поэтому проверка покрытия ценой здесь
    # неприменима, как и для обычных ручных броней.
    booking = Booking.objects.create(
        unit=mapping.unit,
        check_in=result['check_in'],
        check_out=result['check_out'],
        guests_count=result.get('guests_count', 1),
        total_price=result.get('total_price', 0),
        source='channel',
        is_manual=True,
        status='confirmed',
        channel_connection=connection,
    )
    BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

    return JsonResponse({'status': 'ok', 'booking_id': booking.id})
