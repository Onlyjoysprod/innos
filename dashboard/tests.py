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
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-05', 1000)
        guest = Guest.objects.create(created_by=self.user, first_name='A', last_name='B', email='ab@test.local', phone='+79990000000')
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
        unit = Unit.objects.create(hotel=hotel, name='R2', adult_capacity=2)
        near_checkin = date.today() + timedelta(days=2)
        near_checkout = near_checkin + timedelta(days=3)
        rate_plan = make_rate_plan_with_price(self.user, unit, near_checkin, near_checkout, 1000)
        Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in=near_checkin, check_out=near_checkout, guests_count=1
        )

        resp = self.client.get('/api/v1/dashboard/upcoming/?days=7')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['check_ins']), 1)

    def test_revenue_separates_owner_income_from_platform_service_fee(self):
        """
        manual_bookings_total — реальный доход владельца (оплата проживания
        напрямую, платформа не касается). service_fee_collected — отдельная,
        не связанная с ним выручка ПЛАТФОРМЫ (сервисный сбор через виджет).
        """
        from payments.models import Payment, PaymentProvider
        from django.utils import timezone

        hotel = Hotel.objects.create(user=self.user, name='H3', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R3', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-03', 1000)
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='rev@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, source='widget', check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, total_price=2000,
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_dashboard_provider__',
            defaults=dict(name='Dashboard Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        # Сервисный сбор платформы — не доход владельца.
        Payment.objects.create(
            user=self.user, booking=booking, provider=provider, amount=150,
            payment_type='service_fee', status='paid', customer_email='rev@test.local',
            paid_at=timezone.now(),
        )
        # Оплата проживания напрямую владельцу — его реальный доход, платформа не касается.
        Payment.objects.create(
            user=self.user, booking=booking, amount=2000,
            payment_type='manual', status='paid',
            customer_email='rev@test.local', paid_at=timezone.now(),
        )

        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_total']), 2000.0)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_this_month']), 2000.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_collected']), 150.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_collected_this_month']), 150.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_pending']), 0.0)


class DashboardOccupancyAndWarningsTests(APITestCase):
    """stats: occupancy (% занятости) и warnings.unpriced_units (нет цены на ближайшие дни)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('occupancy_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_occupancy_percent_reflects_partial_booking(self):
        from datetime import date, timedelta
        unit = Unit.objects.create(hotel=self.hotel, name='R1', adult_capacity=2)
        today = date.today()
        rate_plan = make_rate_plan_with_price(self.user, unit, today, today + timedelta(days=10), 1000)
        Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in=today, check_out=today + timedelta(days=2), guests_count=1
        )

        resp = self.client.get('/api/v1/dashboard/stats/?days=10')
        self.assertEqual(resp.status_code, 200, resp.data)
        occupancy = resp.data['occupancy']
        self.assertEqual(occupancy['horizon_days'], 10)
        self.assertEqual(occupancy['total_unit_nights'], 10)  # 1 юнит * 10 дней
        self.assertEqual(occupancy['occupied_unit_nights'], 2)
        self.assertEqual(float(occupancy['percent']), 20.0)

    def test_occupancy_zero_when_no_units(self):
        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(float(resp.data['occupancy']['percent']), 0.0)

    def test_unpriced_unit_flagged_when_price_has_gap(self):
        from datetime import date, timedelta
        unit = Unit.objects.create(hotel=self.hotel, name='Gappy', adult_capacity=2)
        today = date.today()
        # Цена есть только на первые 3 дня из 10 — остаток горизонта не покрыт.
        make_rate_plan_with_price(self.user, unit, today, today + timedelta(days=3), 1000, available_front_desk=True)

        resp = self.client.get('/api/v1/dashboard/stats/?days=10')
        self.assertEqual(resp.status_code, 200, resp.data)
        unpriced_ids = {u['id'] for u in resp.data['warnings']['unpriced_units']}
        self.assertIn(unit.id, unpriced_ids)

    def test_fully_priced_unit_not_flagged(self):
        from datetime import date, timedelta
        unit = Unit.objects.create(hotel=self.hotel, name='FullyPriced', adult_capacity=2)
        today = date.today()
        make_rate_plan_with_price(
            self.user, unit, today, today + timedelta(days=10), 1000, available_front_desk=True
        )

        resp = self.client.get('/api/v1/dashboard/stats/?days=10')
        self.assertEqual(resp.status_code, 200, resp.data)
        unpriced_ids = {u['id'] for u in resp.data['warnings']['unpriced_units']}
        self.assertNotIn(unit.id, unpriced_ids)

    def test_days_must_be_positive_integer(self):
        resp = self.client.get('/api/v1/dashboard/stats/?days=0')
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get('/api/v1/dashboard/stats/?days=abc')
        self.assertEqual(resp.status_code, 400)
