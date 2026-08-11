import json

from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, make_tariff, create_active_user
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

    def _url(self, secret=None):
        return f'/api/channels/webhook/{self.channel.slug}/{secret or self.connection.webhook_secret}/'

    def test_webhook_creates_booking_from_channel(self):
        resp = self.client.post(
            self._url(), data=json.dumps({'external_unit_id': 'ext-1'}), content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        booking = Booking.objects.get(id=resp.json()['booking_id'])
        self.assertEqual(booking.source, 'channel')
        self.assertTrue(booking.is_manual)
        self.assertEqual(booking.unit_id, self.unit.id)
        self.assertEqual(booking.channel_connection_id, self.connection.id)

    def test_webhook_rejects_owners_public_key_instead_of_webhook_secret(self):
        """
        Баг из аудита безопасности: раньше подключение искалось по
        User.public_key — тому же ключу, что открыто встроен в публичный
        скрипт виджета бронирования (не секрет по дизайну). Теперь вебхук
        принимает только ChannelConnection.webhook_secret — свой на каждое
        подключение, никогда не светится в публичном виджете.
        """
        self.owner.generate_public_key()
        resp = self.client.post(
            self._url(secret=self.owner.public_key),
            data=json.dumps({'external_unit_id': 'ext-1'}), content_type='application/json',
        )
        self.assertEqual(resp.status_code, 404)

    def test_webhook_rejects_double_booking_on_occupied_dates(self):
        """
        Раньше вебхук создавал Booking(status='confirmed') безусловно, без
        проверки доступности — юнит можно было задвоить поверх уже
        существующей брони (прямой/через виджет/другой канал).
        """
        from datetime import date, timedelta
        Booking.objects.create(
            unit=self.unit, check_in=date.today() + timedelta(days=10), check_out=date.today() + timedelta(days=13),
            guests_count=1, total_price=1000, status='confirmed', is_manual=True,
        )
        resp = self.client.post(
            self._url(), data=json.dumps({'external_unit_id': 'ext-1'}), content_type='application/json'
        )
        self.assertEqual(resp.status_code, 409, resp.content)


class ChannelConnectionTariffLimitTests(APITestCase):
    """Лимит подключений каналов продаж — по тарифу владельца, как max_hotels/max_units."""

    def setUp(self):
        self.channel_a = SalesChannel.objects.create(name='Channel A', slug='__limit_test_a__', is_active=True)
        self.channel_b = SalesChannel.objects.create(name='Channel B', slug='__limit_test_b__', is_active=True)

    def test_trial_tariff_has_no_channels_by_default(self):
        user = create_active_user('channel_limit_trial', tariff=make_trial_tariff())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))
        resp = self.client.post('/api/v1/channel-connections/', data={'channel': self.channel_a.id}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_limit_allows_up_to_max_then_rejects(self):
        tariff = make_tariff('__channel_limit_test__', max_sales_channels=1)
        user = create_active_user('channel_limit_user', tariff=tariff)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))

        r1 = self.client.post('/api/v1/channel-connections/', data={'channel': self.channel_a.id}, format='json')
        self.assertEqual(r1.status_code, 201, r1.data)

        r2 = self.client.post('/api/v1/channel-connections/', data={'channel': self.channel_b.id}, format='json')
        self.assertEqual(r2.status_code, 400, r2.data)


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
