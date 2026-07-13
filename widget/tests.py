import json
from datetime import date, timedelta

from django.core import mail
from rest_framework.test import APITestCase

from accounts.testing_utils import make_trial_tariff, create_active_user, make_rate_plan_with_price
from hotels.models import Hotel
from units.models import Unit
from bookings.models import Booking
from payments.models import PaymentProvider


class WidgetBookingFlowTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_owner', tariff=self.trial)
        self.owner.generate_public_key()
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Widget Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', capacity=2, is_active=True)
        self.check_in = date.today() + timedelta(days=20)
        self.check_out = self.check_in + timedelta(days=3)
        make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1000,
            available_booking_engine=True,
        )
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_widget_provider__',
            defaults=dict(
                name='Widget Test Provider', config={}, is_active=True, is_default=True,
                commission_percent=0, commission_fixed=0, handler_class=''
            )
        )

    def test_list_hotels_by_public_key(self):
        resp = self.client.get(f'/api/widget/{self.owner.public_key}/hotels/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]['name'], 'Widget Hotel')

    def test_list_units_and_price_for_period(self):
        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['price_for_period'], '3000.00')

    def test_unknown_public_key_404(self):
        resp = self.client.get('/api/widget/deadbeefdeadbeefdeadbeefdeadbeef/hotels/')
        self.assertEqual(resp.status_code, 404)

    def test_create_booking_as_anonymous_guest(self):
        resp = self.client.post(f'/api/widget/{self.owner.public_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIn('guest_access_token', resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.source, 'widget')
        self.assertEqual(booking.status, 'pending')
        self.assertEqual(str(booking.total_price), '3000.00')
        self.assertEqual(len(mail.outbox), 1)

    def test_cannot_book_unavailable_dates(self):
        resp = self.client.post(f'/api/widget/{self.owner.public_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in + timedelta(days=100)),
            'check_out': str(self.check_out + timedelta(days=100)),
            'guests_count': 1,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
        })
        self.assertEqual(resp.status_code, 400)

    def _create_booking(self):
        resp = self.client.post(f'/api/widget/{self.owner.public_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
        })
        return resp.data['id'], resp.data['guest_access_token']

    def test_retrieve_booking_requires_correct_token(self):
        booking_id, token = self._create_booking()

        ok = self.client.get(f'/api/widget/{self.owner.public_key}/bookings/{booking_id}/?token={token}')
        self.assertEqual(ok.status_code, 200)

        no_token = self.client.get(f'/api/widget/{self.owner.public_key}/bookings/{booking_id}/')
        self.assertEqual(no_token.status_code, 400)

        wrong_token = self.client.get(
            f'/api/widget/{self.owner.public_key}/bookings/{booking_id}/?token=00000000-0000-0000-0000-000000000000'
        )
        self.assertEqual(wrong_token.status_code, 400)

    def test_pay_and_webhook_confirms_booking(self):
        booking_id, token = self._create_booking()

        pay_resp = self.client.post(
            f'/api/widget/{self.owner.public_key}/bookings/{booking_id}/pay/?token={token}',
            data={'payment_type': 'full'},
        )
        self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
        payment_data = pay_resp.data
        self.assertEqual(payment_data['status'], 'pending')

        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(booking.unit.user.id, self.owner.id)

        from payments.models import Payment
        payment = Payment.objects.get(id=payment_data['id'])
        self.assertEqual(payment.user_id, self.owner.id)
        self.assertEqual(payment.booking_id, booking.id)

        webhook_resp = self.client.post(
            f'/api/payments/webhook/{self.provider.slug}/',
            data=json.dumps({'external_id': payment.external_id, 'status': 'paid'}),
            content_type='application/json',
        )
        self.assertEqual(webhook_resp.status_code, 200)

        payment.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(booking.status, 'confirmed')

    def test_pay_requires_correct_token(self):
        booking_id, _token = self._create_booking()
        resp = self.client.post(
            f'/api/widget/{self.owner.public_key}/bookings/{booking_id}/pay/?token=wrong-token',
            data={'payment_type': 'full'},
        )
        self.assertEqual(resp.status_code, 400)


class WidgetServicesTests(APITestCase):
    def setUp(self):
        from services.models import Service
        from units.models import UnitService

        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_services_owner', tariff=self.trial)
        self.owner.generate_public_key()
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Widget Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', capacity=2, is_active=True)
        self.check_in = date.today() + timedelta(days=20)
        self.check_out = self.check_in + timedelta(days=3)
        self.rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1000,
            available_booking_engine=True,
        )
        self.wifi = Service.objects.create(user=self.owner, name='Wi-Fi', price=0)
        self.spa = Service.objects.create(user=self.owner, name='Спа', price=500)
        UnitService.objects.create(unit=self.unit, service=self.wifi, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.spa, is_available=True)

    def test_unit_list_shows_free_service_as_included_and_paid_as_optional(self):
        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        services = results[0]['services']
        included_names = [s['name'] for s in services['included']]
        optional_names = [s['name'] for s in services['optional']]
        self.assertIn('Wi-Fi', included_names)
        self.assertIn('Спа', optional_names)

    def test_included_rate_plan_service_shown_as_included(self):
        self.rate_plan.included_services.add(self.spa)
        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        services = results[0]['services']
        included_names = [s['name'] for s in services['included']]
        self.assertIn('Спа', included_names)

    def test_booking_with_additional_service_increases_total_price(self):
        resp = self.client.post(f'/api/widget/{self.owner.public_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 1,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
            'additional_service_ids': [self.spa.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 3 ночи * 1000 = 3000 + 500*3 = 4500
        self.assertEqual(float(resp.data['total_price']), 4500.0)

        booking = Booking.objects.get(id=resp.data['id'])
        self.assertTrue(booking.booking_services.filter(service=self.wifi, price_at_booking=0).exists())
        spa_bs = booking.booking_services.get(service=self.spa)
        self.assertEqual(spa_bs.quantity, 3)
        self.assertEqual(spa_bs.price_at_booking, 500)

    def test_unit_list_shows_checkin_options(self):
        self.rate_plan.early_checkin_enabled = True
        self.rate_plan.early_checkin_mode = 'percent'
        self.rate_plan.early_checkin_percent = 50
        self.rate_plan.save()
        # Тариф теперь поддерживает функцию, но уже существующий (созданный
        # в setUp до этого) RatePlanRestriction по-прежнему хранит старый
        # дефолт (early_checkin_allowed=False) — как и в реальном сценарии,
        # владельцу нужно явно включить опцию на календаре для этого диапазона.
        from rateplans.models import RatePlanUnit, set_restriction
        rpu = RatePlanUnit.objects.get(rate_plan=self.rate_plan, unit=self.unit)
        set_restriction(rpu, self.check_in, self.check_out, early_checkin_allowed=True)

        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        options = results[0]['checkin_options']
        self.assertTrue(options['early_checkin']['available'])
        self.assertEqual(float(options['early_checkin']['estimated_fee']), 500.0)

    def test_unit_list_shows_no_guarantee_by_default(self):
        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(results[0]['guarantee'], {'type': 'none'})

    def test_unit_list_shows_prepayment_guarantee(self):
        self.rate_plan.guarantee_type = 'prepayment'
        self.rate_plan.guarantee_prepayment_type = 'percent'
        self.rate_plan.guarantee_prepayment_percent_base = 'total'
        self.rate_plan.guarantee_prepayment_percent = 40
        self.rate_plan.save()

        resp = self.client.get(
            f'/api/widget/{self.owner.public_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        guarantee = results[0]['guarantee']
        self.assertEqual(guarantee['type'], 'prepayment')
        # 3 ночи * 1000 = 3000, 40% = 1200
        self.assertEqual(float(guarantee['deposit_amount']), 1200.0)
        self.assertEqual(float(guarantee['full_amount']), 3000.0)
