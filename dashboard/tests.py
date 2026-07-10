from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user
from hotels.models import Hotel
from units.models import Unit, UnitPrice
from bookings.models import Guest, Booking, BookingGuest


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class DashboardStatsTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('dashboarder', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_stats_empty_account(self):
        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['subscription']['tariff'], self.trial.name)
        self.assertTrue(resp.data['subscription']['is_active'])
        self.assertEqual(resp.data['counts']['hotels'], 0)
        self.assertEqual(resp.data['bookings']['total'], 0)

    def test_stats_reflects_created_objects_and_bookings(self):
        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', capacity=2)
        UnitPrice.objects.create(unit=unit, start_date='2026-09-01', end_date='2026-09-05', price=1000)
        guest = Guest.objects.create(created_by=self.user, first_name='A', last_name='B', email='ab@test.local', phone='+1')
        booking = Booking.objects.create(unit=unit, check_in='2026-09-01', check_out='2026-09-05', guests_count=1)
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['counts']['hotels'], 1)
        self.assertEqual(resp.data['counts']['units'], 1)
        self.assertEqual(resp.data['bookings']['total'], 1)
        self.assertEqual(resp.data['bookings']['pending'], 1)

    def test_upcoming_returns_bookings_within_horizon(self):
        from datetime import date, timedelta
        hotel = Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R2', capacity=2)
        near_checkin = date.today() + timedelta(days=2)
        near_checkout = near_checkin + timedelta(days=3)
        UnitPrice.objects.create(unit=unit, start_date=near_checkin, end_date=near_checkout, price=1000)
        Booking.objects.create(
            unit=unit, check_in=near_checkin, check_out=near_checkout, guests_count=1
        )

        resp = self.client.get('/api/v1/dashboard/upcoming/?days=7')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['check_ins']), 1)
