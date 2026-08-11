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
        self.assertEqual(resp.data['subscription']['tariff'], self.trial.plan.name)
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
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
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
        self.assertEqual(float(resp.data['revenue']['manual_bookings_gross_total']), 2000.0)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_refunded_total']), 0.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_collected']), 150.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_collected_this_month']), 150.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_gross_total']), 150.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_refunded_total']), 0.0)
        self.assertEqual(float(resp.data['revenue']['service_fee_pending']), 0.0)

    def test_refunds_reduce_net_but_not_gross_and_are_scoped_by_refunded_at(self):
        """
        Возврат (полный manual через process_refund, и частичный manual через
        record_manual_refund) не должен уменьшать *_gross_total (деньги реально
        были получены), только *_refunded_total и net (manual_bookings_total).
        this_month возврата считается по refunded_at, а не по paid_at исходного
        платежа — оплата и возврат в разных месяцах не должны "стирать" друг друга.
        """
        from datetime import datetime
        from payments.models import Payment, PaymentProvider
        from bookings.services import record_manual_refund
        from django.utils import timezone as dj_timezone

        hotel = Hotel.objects.create(user=self.user, name='HR', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='RR', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-05-01', '2026-05-03', 1000)
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='refund@test.local', phone='+79990000000'
        )

        # Оплачена в мае, частично возвращена в июне — разные месяцы.
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-05-01', check_out='2026-05-03',
            guests_count=1, total_price=2000,
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        may_dt = dj_timezone.make_aware(datetime(2026, 5, 10, 12, 0, 0))
        june_dt = dj_timezone.make_aware(datetime(2026, 6, 5, 12, 0, 0))
        payment = Payment.objects.create(
            user=self.user, booking=booking, amount=2000,
            payment_type='manual', status='paid', customer_email='refund@test.local', paid_at=may_dt,
        )
        record_manual_refund(booking, amount=500)
        # record_manual_refund проставляет refunded_at=timezone.now() (реальное "сейчас" теста) —
        # переносим задним числом в июнь напрямую через queryset.update(), минуя save().
        Payment.objects.filter(pk=payment.pk).update(refunded_at=june_dt)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')  # частичный возврат не меняет статус
        self.assertEqual(float(payment.refunded_amount), 500.0)

        resp_may = self.client.get('/api/v1/dashboard/stats/?month=2026-05')
        self.assertEqual(resp_may.status_code, 200, resp_may.data)
        # Май: получили 2000 (gross), возврата в мае не было (refunded_at=июнь).
        self.assertEqual(float(resp_may.data['revenue']['manual_bookings_gross_this_month']), 2000.0)
        self.assertEqual(float(resp_may.data['revenue']['manual_bookings_refunded_this_month']), 0.0)
        self.assertEqual(float(resp_may.data['revenue']['manual_bookings_this_month']), 2000.0)

        resp_june = self.client.get('/api/v1/dashboard/stats/?month=2026-06')
        self.assertEqual(resp_june.status_code, 200, resp_june.data)
        # Июнь: возврат 500 случился здесь, оплаты в июне не было.
        self.assertEqual(float(resp_june.data['revenue']['manual_bookings_gross_this_month']), 0.0)
        self.assertEqual(float(resp_june.data['revenue']['manual_bookings_refunded_this_month']), 500.0)
        self.assertEqual(float(resp_june.data['revenue']['manual_bookings_this_month']), -500.0)

        # Всегда (без month) — gross за всё время не уменьшился возвратом, net уменьшился.
        resp_total = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp_total.status_code, 200, resp_total.data)
        self.assertEqual(float(resp_total.data['revenue']['manual_bookings_gross_total']), 2000.0)
        self.assertEqual(float(resp_total.data['revenue']['manual_bookings_refunded_total']), 500.0)
        self.assertEqual(float(resp_total.data['revenue']['manual_bookings_total']), 1500.0)

    def test_month_param_scopes_revenue_and_booking_counts_to_requested_month(self):
        """
        ?month=YYYY-MM должен считать manual_bookings_this_month/
        service_fee_collected_this_month (по paid_at) и bookings_this_month
        (по created_at) строго за указанный месяц, а не за текущий.
        """
        from datetime import datetime
        from payments.models import Payment, PaymentProvider
        from django.utils import timezone as dj_timezone

        hotel = Hotel.objects.create(user=self.user, name='HM', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='RM', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-05-01', '2026-05-03', 1000)
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-05-01', check_out='2026-05-03',
            guests_count=1, total_price=1000,
        )
        may_dt = dj_timezone.make_aware(datetime(2026, 5, 15, 12, 0, 0))
        # created_at — auto_now_add, переносим задним числом напрямую через queryset.update(),
        # минуя save() (иначе auto_now_add перезапишет значение текущим временем).
        Booking.objects.filter(pk=booking.pk).update(created_at=may_dt)

        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_dashboard_month_provider__',
            defaults=dict(name='Dashboard Month Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        Payment.objects.create(
            user=self.user, booking=booking, provider=provider, amount=1000,
            payment_type='manual', status='paid', customer_email='m@test.local', paid_at=may_dt,
        )

        resp = self.client.get('/api/v1/dashboard/stats/?month=2026-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_this_month']), 1000.0)
        self.assertEqual(resp.data['bookings_this_month']['total'], 1)
        self.assertEqual(resp.data['bookings_this_month']['pending'], 1)
        # all-time bookings/manual_bookings_total не зависят от month.
        self.assertEqual(resp.data['bookings']['total'], 1)
        self.assertEqual(float(resp.data['revenue']['manual_bookings_total']), 1000.0)

        resp_other_month = self.client.get('/api/v1/dashboard/stats/?month=2026-06')
        self.assertEqual(resp_other_month.status_code, 200, resp_other_month.data)
        self.assertEqual(float(resp_other_month.data['revenue']['manual_bookings_this_month']), 0.0)
        self.assertEqual(resp_other_month.data['bookings_this_month']['total'], 0)

    def test_month_param_invalid_format_returns_400(self):
        resp = self.client.get('/api/v1/dashboard/stats/?month=2026-13')
        self.assertEqual(resp.status_code, 400)
        resp = self.client.get('/api/v1/dashboard/stats/?month=not-a-month')
        self.assertEqual(resp.status_code, 400)

    def test_amount_due_total_reflects_unpaid_remainder_and_excludes_canceled(self):
        """
        revenue.amount_due_total = сумма Booking.get_amount_due() по всем не-canceled
        бронях владельца — не зависит от month, и не включает отменённые брони.
        """
        from payments.models import Payment, PaymentProvider

        hotel = Hotel.objects.create(user=self.user, name='HD', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='RD', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-03', 1000)
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, total_price=2000,
        )
        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_dashboard_amount_due_provider__',
            defaults=dict(name='Dashboard AmountDue Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        Payment.objects.create(
            user=self.user, booking=booking, provider=provider, amount=500,
            payment_type='manual', status='paid', customer_email='d@test.local',
        )

        canceled_rate_plan = make_rate_plan_with_price(self.user, unit, '2026-10-01', '2026-10-03', 1000)
        Booking.objects.create(
            unit=unit, rate_plan=canceled_rate_plan, check_in='2026-10-01', check_out='2026-10-03',
            guests_count=1, total_price=5000, status='canceled',
        )

        resp = self.client.get('/api/v1/dashboard/stats/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['revenue']['amount_due_total']), 1500.0)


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

    def test_occupancy_scoped_to_month_param_instead_of_days_horizon(self):
        """
        ?month=YYYY-MM переключает occupancy на весь указанный календарный
        месяц (а не "сегодня + days дней вперёд") — актуально для
        прошлого/будущего месяца, где скользящее окно от сегодня не имеет
        смысла. ?days= в этом случае игнорируется для occupancy.
        """
        unit = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-05-01', '2026-05-31', 1000)
        # Занято 2 ночи (10-12 мая) из 31 дня мая.
        Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-05-10', check_out='2026-05-12', guests_count=1
        )

        resp = self.client.get('/api/v1/dashboard/stats/?month=2026-05&days=10')
        self.assertEqual(resp.status_code, 200, resp.data)
        occupancy = resp.data['occupancy']
        self.assertEqual(occupancy['horizon_days'], 31)  # дней в мае, не days=10
        self.assertEqual(occupancy['total_unit_nights'], 31)
        self.assertEqual(occupancy['occupied_unit_nights'], 2)
        self.assertEqual(float(occupancy['percent']), round(2 / 31 * 100, 1))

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
