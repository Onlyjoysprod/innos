import json

from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user
from hotels.models import Hotel
from units.models import Unit
from bookings.models import Booking
from .models import SalesChannel, ChannelConnection, UnitChannelMapping
from .handlers import get_handler, TestChannelHandler


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class ChannelHandlerDispatchTests(APITestCase):
    def test_get_handler_returns_test_handler_for_configured_slug(self):
        channel = SalesChannel.objects.create(
            name='__test_channel__', slug='__test_channel__', is_active=True,
            handler_class='sales_channels.handlers.TestChannelHandler'
        )
        connection = ChannelConnection.objects.create(
            user=create_active_user('channel_user', tariff=make_trial_tariff()),
            channel=channel,
        )
        handler = get_handler(connection)
        self.assertIsInstance(handler, TestChannelHandler)
        self.assertEqual(handler.push_availability(None, None, None), {'success': True})

    def test_get_handler_falls_back_to_test_handler_when_class_missing(self):
        channel = SalesChannel.objects.create(
            name='__test_channel_2__', slug='__test_channel_2__', is_active=True, handler_class=''
        )
        connection = ChannelConnection.objects.create(
            user=create_active_user('channel_user_2', tariff=make_trial_tariff()),
            channel=channel,
        )
        handler = get_handler(connection)
        self.assertIsInstance(handler, TestChannelHandler)


class ChannelWebhookTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('channel_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.channel = SalesChannel.objects.create(
            name='__test_webhook_channel__', slug='__test_webhook_channel__', is_active=True,
            handler_class='sales_channels.tests.FakeIncomingBookingHandler'
        )
        self.connection = ChannelConnection.objects.create(user=self.owner, channel=self.channel)
        self.mapping = UnitChannelMapping.objects.create(
            connection=self.connection, unit=self.unit, external_unit_id='ext-1'
        )

    def test_webhook_creates_booking_from_channel(self):
        url = f'/api/channels/webhook/{self.channel.slug}/{self.owner.public_key or ""}/'
        # public_key может быть не сгенерирован — генерируем перед вызовом
        if not self.owner.public_key:
            self.owner.generate_public_key()
            url = f'/api/channels/webhook/{self.channel.slug}/{self.owner.public_key}/'

        resp = self.client.post(
            url, data=json.dumps({'external_unit_id': 'ext-1'}), content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        booking = Booking.objects.get(id=resp.json()['booking_id'])
        self.assertEqual(booking.source, 'channel')
        self.assertTrue(booking.is_manual)
        self.assertEqual(booking.unit_id, self.unit.id)


class FakeIncomingBookingHandler:
    """Хендлер-заглушка для теста вебхука — эмулирует реальный формат канала."""

    def __init__(self, connection):
        self.connection = connection

    def process_webhook(self, request):
        from datetime import date, timedelta
        data = json.loads(request.body)
        return {
            'external_unit_id': data['external_unit_id'],
            'check_in': date.today() + timedelta(days=10),
            'check_out': date.today() + timedelta(days=13),
            'guests_count': 2,
            'total_price': 5000,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'ivan@test.local',
            'phone': '+79990000000',
        }
