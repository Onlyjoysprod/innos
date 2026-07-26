# sales_channels/webhooks.py

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from bookings.models import Guest, Booking, BookingGuest
from .models import SalesChannel, ChannelConnection, UnitChannelMapping
from .handlers import get_handler


@csrf_exempt
@require_POST
def channel_webhook(request, channel_slug, public_key):
    """
    Вебхук канала продаж — приём новой брони. Находит подключение по slug
    канала и public_key владельца, дальше формат запроса разбирает handler
    конкретного канала (process_webhook), а сама эта функция уже
    универсально создаёт Booking(source='channel') по нормализованному
    результату.

    Ожидаемый результат handler.process_webhook(request):
        {'external_unit_id', 'check_in', 'check_out', 'guests_count',
         'total_price', 'first_name', 'last_name', 'email', 'phone'}
    """
    channel = SalesChannel.objects.filter(slug=channel_slug, is_active=True).first()
    if not channel:
        return JsonResponse({'error': 'Channel not found'}, status=404)

    connection = ChannelConnection.objects.filter(
        channel=channel, user__public_key=public_key, is_active=True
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
