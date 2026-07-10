from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user, make_rate_plan_with_price
from hotels.models import Hotel
from units.models import Unit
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
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-05', 1000)
        guest = Guest.objects.create(created_by=self.user, first_name='A', last_name='B', email='ab@test.local', phone='+1')
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-05', guests_count=1
        )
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
        rate_plan = make_rate_plan_with_price(self.user, unit, near_checkin, near_checkout, 1000)
        Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in=near_checkin, check_out=near_checkout, guests_count=1
        )

        resp = self.client.get('/api/v1/dashboard/upcoming/?days=7')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['check_ins']), 1)

    def test_revenue_separates_manual_bookings_from_service_payments(self):
        from payments.models import Payment, PaymentProvider

        hotel = Hotel.objects.create(user=self.user, name='H3', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R3', capacity=2)
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='rev@test.local', phone='+1'
        )
        manual_booking = Booking.objects.create(
            unit=unit, check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
            is_manual=True, total_price=2000,
        )
        BookingGuest.objects.create(booking=manual_booking, guest=guest, is_main=True)

        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_dashboard_provider__',
            defaults=dict(name='Dashboard Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        # Оплата через сервис (обычная бронь, отдельная от ручной).
        from django.utils import timezone
        Payment.objects.create(
            user=self.user, provider=provider, amount=3000,
            payment_type='full', status='paid', customer_email='rev@test.local',
            paid_at=timezone.now(),
        )
        # Зафиксированная комиссия по ручной брони — не проходит через сервис,
        # не должна попадать в total_paid.
        Payment.objects.create(
            user=self.user, booking=manual_booking, amount=2000, commission=200,
            amount_after_commission=1800, payment_type='manual', status='paid',
            customer_email='rev@test.local',
        )

        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(float(resp.data['revenue']['total_paid']), 3000.0)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_total']), 2000.0)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_this_month']), 2000.0)
        self.assertEqual(float(resp.data['revenue']['total_combined']), 5000.0)
        self.assertEqual(float(resp.data['revenue']['this_month_combined']), 5000.0)
        self.assertEqual(float(resp.data['revenue']['commission_from_manual_bookings']), 200.0)
