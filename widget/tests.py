import json
from datetime import date, timedelta
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import (
    make_trial_tariff, make_tariff, create_active_user, create_manager_user, make_rate_plan, make_rate_plan_with_price,
    add_rate_plan_period,
)
from hotels.models import Hotel
from units.models import Unit, UnitCategory
from bookings.models import Booking
from payments.models import PaymentProvider
from widget.models import Widget


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class WidgetBookingFlowTests(APITestCase):
    def setUp(self):
        # LocMemCache персистентен на весь прогон тестов (не per-TestCase) —
        # без сброса лимит WidgetBookingThrottle (10/hour, по IP) исчерпывается
        # суммарно по всем тестовым классам, создающим брони через виджет.
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Widget Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=2, is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Test Widget')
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
                commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler'
            )
        )

    def test_list_hotels_by_widget_key(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/hotels/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]['name'], 'Widget Hotel')

    def test_list_units_and_price_for_period(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['price_for_period'], '3000.00')

    def test_unknown_widget_key_404(self):
        resp = self.client.get('/api/widget/deadbeefdeadbeefdeadbeefdeadbeef/hotels/')
        self.assertEqual(resp.status_code, 404)

    def test_inactive_widget_404(self):
        self.widget.is_active = False
        self.widget.save(update_fields=['is_active'])
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/hotels/')
        self.assertEqual(resp.status_code, 404)

    def test_create_booking_as_anonymous_guest(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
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
        # У владельца нет активной PlatformCommission (дефолт в этом тесте) —
        # сервисный сбор 0, платить нечего, бронь сразу "ожидает
        # подтверждения" (pending), не awaiting_payment. См.
        # test_create_booking_with_service_fee_configured_starts_as_awaiting_payment.
        self.assertEqual(booking.status, 'pending')
        self.assertEqual(booking.widget_id, self.widget.id)
        self.assertEqual(str(booking.total_price), '3000.00')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(resp.data['booking_number'], booking.booking_number)
        self.assertRegex(booking.booking_number, r'^BK-\d{4}-\d{6}$')

    def test_create_booking_with_service_fee_configured_starts_as_awaiting_payment(self):
        from payments.models import PlatformCommission
        commission = PlatformCommission.objects.create(
            name='__test_widget_fee_commission__', commission_percent=Decimal('10'), is_active=True,
        )
        self.owner.platform_commission = commission
        self.owner.save()

        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'guest_fee@test.local', 'phone': '+79990000002',
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.status, 'awaiting_payment')

    def test_guarantee_type_on_rate_plan_no_longer_affects_widget_booking_status(self):
        """guarantee_type=prepayment больше не гейтит виджет — статус зависит только от PlatformCommission владельца."""
        unit2 = Unit.objects.create(hotel=self.hotel, name='Room 2', adult_capacity=2, is_active=True)
        make_rate_plan_with_price(
            self.owner, unit2, self.check_in, self.check_out, 1000,
            available_booking_engine=True, guarantee_type='prepayment',
            guarantee_prepayment_type='percent', guarantee_prepayment_percent_base='total',
            guarantee_prepayment_percent=40,
        )
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': unit2.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'guest_prepayment@test.local', 'phone': '+79990000002',
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        # Владелец без активной PlatformCommission — сбор 0, статус pending.
        self.assertEqual(booking.status, 'pending')

    def test_cannot_book_unavailable_dates(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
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

    def _widget_rate_plan(self):
        from rateplans.models import RatePlan
        return RatePlan.objects.filter(rate_plan_units__unit=self.unit).first()

    def test_create_booking_with_requested_early_checkin_adds_fee_and_flag(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan = self._widget_rate_plan()
        plan.early_checkin_enabled = True
        plan.early_checkin_mode = 'fixed'
        plan.early_checkin_fixed_amount = Decimal('200')
        plan.save()
        rpu = RatePlanUnit.objects.get(rate_plan=plan, unit=self.unit)
        set_restriction(rpu, self.check_in, self.check_in, early_checkin_allowed=True)

        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'early@test.local', 'phone': '+79990000010',
            'requested_early_checkin': True,
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(resp.data['requested_early_checkin'])
        self.assertEqual(resp.data['early_checkin_fee'], '200.00')
        self.assertEqual(resp.data['total_price'], '3200.00')  # 3000 проживание + 200 доплата
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertTrue(booking.requested_early_checkin)
        self.assertEqual(booking.early_checkin_fee, Decimal('200'))
        self.assertEqual(booking.total_price, Decimal('3200'))

    def test_create_booking_with_requested_early_checkin_rejected_when_not_allowed(self):
        """early_checkin_enabled=False у тарифа (дефолт в setUp) — запрос отклоняется."""
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'early_reject@test.local', 'phone': '+79990000011',
            'requested_early_checkin': True,
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_early_checkin', resp.data)

    def test_create_booking_hourly_early_checkin_requires_hours(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan = self._widget_rate_plan()
        plan.early_checkin_enabled = True
        plan.early_checkin_mode = 'hourly'
        plan.save()
        rpu = RatePlanUnit.objects.get(rate_plan=plan, unit=self.unit)
        set_restriction(rpu, self.check_in, self.check_in, early_checkin_allowed=True)

        missing_hours = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'early_hourly@test.local', 'phone': '+79990000012',
            'requested_early_checkin': True,
        })
        self.assertEqual(missing_hours.status_code, 400)
        self.assertIn('early_checkin_hours', missing_hours.data)

        with_hours = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'early_hourly2@test.local', 'phone': '+79990000013',
            'requested_early_checkin': True,
            'early_checkin_hours': 3,
        })
        self.assertEqual(with_hours.status_code, 201, with_hours.data)
        self.assertEqual(with_hours.data['early_checkin_hours'], 3)

    def test_create_booking_with_requested_late_checkout_adds_fee_and_flag(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan = self._widget_rate_plan()
        plan.late_checkout_enabled = True
        plan.late_checkout_mode = 'fixed'
        plan.late_checkout_fixed_amount = Decimal('150')
        plan.save()
        rpu = RatePlanUnit.objects.get(rate_plan=plan, unit=self.unit)
        last_night = self.check_out - timedelta(days=1)
        set_restriction(rpu, last_night, last_night, late_checkout_allowed=True)

        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'late@test.local', 'phone': '+79990000014',
            'requested_late_checkout': True,
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(resp.data['requested_late_checkout'])
        self.assertEqual(resp.data['late_checkout_fee'], '150.00')
        self.assertEqual(resp.data['total_price'], '3150.00')  # 3000 проживание + 150 доплата
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertTrue(booking.requested_late_checkout)
        self.assertEqual(booking.late_checkout_fee, Decimal('150'))

    def test_create_booking_with_requested_late_checkout_rejected_when_not_allowed(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'late_reject@test.local', 'phone': '+79990000015',
            'requested_late_checkout': True,
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_late_checkout', resp.data)

    def _create_booking(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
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

        ok = self.client.get(f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/?token={token}')
        self.assertEqual(ok.status_code, 200)

        no_token = self.client.get(f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/')
        self.assertEqual(no_token.status_code, 400)

        wrong_token = self.client.get(
            f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/?token=00000000-0000-0000-0000-000000000000'
        )
        self.assertEqual(wrong_token.status_code, 400)

    def _set_owner_service_fee_commission(self):
        from payments.models import PlatformCommission
        commission = PlatformCommission.objects.create(
            name='__test_widget_pay_fee_commission__', commission_percent=Decimal('10'), is_active=True,
        )
        self.owner.platform_commission = commission
        self.owner.save()

    def test_pay_via_test_payment_page_moves_booking_to_pending_not_confirmed(self):
        """
        Сервисный сбор — не оплата проживания: успешный платёж снимает
        awaiting_payment, но переводит бронь в pending (не confirmed).
        total_price остаётся полной (рэковой) ценой — сбор в неё входит, не
        вычитается; paid_amount при этом строго про manual (тут его нет — 0),
        оплаченный сбор виден отдельно в get_service_fee_paid_amount(), а
        amount_due (total_price минус ОБЕ части) всё равно уменьшается на
        сумму сбора.

        Оплата симулируется через test-pay страницу (TestPaymentPageView),
        не через POST /api/payments/webhook/<slug>/ — тот теперь безусловно
        отклоняет TestPaymentHandler, см. security-фикс 2026-08-11.
        """
        self._set_owner_service_fee_commission()
        booking_id, token = self._create_booking()
        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(booking.status, 'awaiting_payment')

        pay_resp = self.client.post(
            f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/pay/?token={token}',
        )
        self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
        payment_data = pay_resp.data
        self.assertEqual(payment_data['status'], 'pending')
        self.assertEqual(payment_data['payment_type'], 'service_fee')
        self.assertEqual(float(payment_data['amount']), 300.0)  # 10% от 3000

        from payments.models import Payment
        payment = Payment.objects.get(id=payment_data['id'])
        self.assertEqual(payment.user_id, self.owner.id)
        self.assertEqual(payment.booking_id, booking.id)

        pay_resp = self.client.post(f'/payments/test-pay/{payment.external_id}/', data={'action': 'pay'})
        self.assertEqual(pay_resp.status_code, 200)

        payment.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(booking.status, 'pending')
        self.assertEqual(booking.total_price, Decimal('3000'))  # рэковая цена, сбор не вычитается
        self.assertEqual(booking.get_paid_amount(), Decimal('0'))  # paid_amount — только manual
        self.assertEqual(booking.get_service_fee_paid_amount(), Decimal('300'))
        self.assertEqual(booking.get_amount_due(), Decimal('2700'))  # 3000 - (0 + 300)
        self.assertEqual(booking.get_amount_due(), Decimal('2700'))

    def test_pay_requires_correct_token(self):
        self._set_owner_service_fee_commission()
        booking_id, _token = self._create_booking()
        resp = self.client.post(
            f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/pay/?token=wrong-token',
        )
        self.assertEqual(resp.status_code, 400)

    def _init_service_fee_payment(self):
        """Бронь с настроенным сбором + инициированный платёж (created/pending, есть payment_url)."""
        self._set_owner_service_fee_commission()
        booking_id, token = self._create_booking()
        pay_resp = self.client.post(
            f'/api/widget/{self.widget.widget_key}/bookings/{booking_id}/pay/?token={token}',
        )
        self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
        return Booking.objects.get(id=booking_id), pay_resp.data

    def test_test_payment_page_get_shows_pay_form(self):
        """
        GET страницы-эмулятора (payments.views_public.TestPaymentPageView) —
        та самая payment_url, которую фронт открывает через window.open (см.
        docstring WidgetBookingPayRequestSerializer: страница не встраивается
        во фрейм и никуда не редиректит, только показывает сумму/кнопки).
        """
        _booking, payment_data = self._init_service_fee_payment()
        resp = self.client.get(payment_data['payment_url'])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '300')  # сумма сбора (10% от 3000)
        self.assertContains(resp, 'Оплатить')

    def test_test_payment_page_pay_action_marks_paid_and_advances_booking(self):
        """Нажатие «Оплатить» на странице-эмуляторе — тот же эффект, что и у настоящего вебхука."""
        booking, payment_data = self._init_service_fee_payment()
        resp = self.client.post(payment_data['payment_url'], data={'action': 'pay'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Оплачено')

        from payments.models import Payment
        payment = Payment.objects.get(id=payment_data['id'])
        booking.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(booking.status, 'pending')  # сбор — не оплата проживания, см. Payment._process_booking_service_fee

    def test_test_payment_page_decline_action_marks_failed_and_cancels_booking(self):
        """
        Кнопка «Ошибка при оплате» — эмуляция отказа гостя/банка, эквивалент
        вебхука со status=failed: бронь освобождается сразу (см.
        payments.services.apply_payment_status_update), не дожидаясь TTL.
        """
        booking, payment_data = self._init_service_fee_payment()
        resp = self.client.post(payment_data['payment_url'], data={'action': 'decline'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Оплата недоступна')

        from payments.models import Payment
        payment = Payment.objects.get(id=payment_data['id'])
        booking.refresh_from_db()
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(booking.status, 'canceled')

    def test_test_payment_page_repeat_post_after_paid_is_idempotent(self):
        """Повторный POST (двойной клик) на уже оплаченном платеже не переобрабатывает его повторно."""
        _booking, payment_data = self._init_service_fee_payment()
        self.client.post(payment_data['payment_url'], data={'action': 'pay'})

        from payments.models import Payment
        payment = Payment.objects.get(id=payment_data['id'])
        paid_at_first = payment.paid_at

        resp = self.client.post(payment_data['payment_url'], data={'action': 'decline'})
        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')  # decline после paid не откатывает статус
        self.assertEqual(payment.paid_at, paid_at_first)

    def test_test_payment_page_unknown_external_id_404(self):
        resp = self.client.get('/payments/test-pay/does-not-exist/')
        self.assertEqual(resp.status_code, 404)


class WidgetAvailabilityTests(APITestCase):
    """GET /api/widget/{widget_key}/availability/ — календарь занятости для виджета (bookings.utils.get_unavailable_calendar_dates)."""

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('availability_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Availability Hotel', address='A', city='C', country='C', is_active=True
        )
        self.category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit_a = Unit.objects.create(
            hotel=self.hotel, category=self.category, name='Room A', adult_capacity=2, is_active=True
        )
        self.unit_b = Unit.objects.create(hotel=self.hotel, name='Room B', adult_capacity=2, is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Availability Widget')
        self.range_start = date.today() + timedelta(days=30)
        self.range_end = self.range_start + timedelta(days=9)  # 10-дневное окно
        # Оба юнита продаются (booking_engine) на весь диапазон запроса.
        make_rate_plan_with_price(
            self.owner, self.unit_a, self.range_start, self.range_end, 1000, available_booking_engine=True,
        )
        make_rate_plan_with_price(
            self.owner, self.unit_b, self.range_start, self.range_end, 1200, available_booking_engine=True,
        )

    def _get_availability(self, **extra_params):
        params = {'date_from': str(self.range_start), 'date_to': str(self.range_end)}
        params.update(extra_params)
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        return self.client.get(f'/api/widget/{self.widget.widget_key}/availability/?{query}')

    def _rate_plan_for(self, unit):
        from rateplans.models import RatePlan
        return RatePlan.objects.filter(rate_plan_units__unit=unit).first()

    def test_all_free_returns_empty_unavailable_dates(self):
        resp = self._get_availability()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['unavailable_dates'], [])

    def test_date_occupied_on_all_units_is_unavailable(self):
        """Обе единицы заняты на одну и ту же ночь — эта дата в unavailable_dates."""
        night = self.range_start + timedelta(days=2)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=night, check_out=night + timedelta(days=1),
            guests_count=1, total_price=1000, source='widget', status='pending',
        )
        Booking.objects.create(
            unit=self.unit_b, rate_plan=self._rate_plan_for(self.unit_b),
            check_in=night, check_out=night + timedelta(days=1),
            guests_count=1, total_price=1200, source='widget', status='pending',
        )
        resp = self._get_availability()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['unavailable_dates'], [str(night)])

    def test_date_occupied_on_one_unit_still_available_via_other(self):
        """Занята только одна единица из двух в области виджета — дата всё ещё доступна в целом."""
        night = self.range_start + timedelta(days=2)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=night, check_out=night + timedelta(days=1),
            guests_count=1, total_price=1000, source='widget', status='pending',
        )
        resp = self._get_availability()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['unavailable_dates'], [])

        # Но если сузить область до занятого юнита — дата пропадает из доступных.
        scoped_resp = self._get_availability(unit_id=self.unit_a.id)
        self.assertEqual(scoped_resp.data['unavailable_dates'], [str(night)])

    def test_date_without_any_price_is_unavailable(self):
        """Ни у одного юнита нет цены на последний день диапазона — недоступен независимо от занятости."""
        from rateplans.models import RatePlanUnit, RatePlanPeriod
        for unit in (self.unit_a, self.unit_b):
            rpu = RatePlanUnit.objects.get(unit=unit)
            RatePlanPeriod.objects.filter(rate_plan_unit=rpu).update(end_date=self.range_end - timedelta(days=1))

        resp = self._get_availability()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['unavailable_dates'], [str(self.range_end)])

    def test_sales_closed_makes_date_unavailable_for_that_unit(self):
        from rateplans.models import RatePlan, RatePlanUnit, set_restriction
        night = self.range_start + timedelta(days=5)
        for unit in (self.unit_a, self.unit_b):
            plan = RatePlan.objects.filter(rate_plan_units__unit=unit).first()
            rpu = RatePlanUnit.objects.get(rate_plan=plan, unit=unit)
            set_restriction(rpu, night, night, sales_closed=True)

        resp = self._get_availability()
        self.assertEqual(resp.data['unavailable_dates'], [str(night)])

    def test_scope_by_hotel_id_and_category_id(self):
        other_hotel = Hotel.objects.create(
            user=self.owner, name='Other Hotel', address='A', city='C', country='C', is_active=True
        )
        other_unit = Unit.objects.create(hotel=other_hotel, name='Other Room', adult_capacity=2, is_active=True)
        make_rate_plan_with_price(
            self.owner, other_unit, self.range_start, self.range_end, 900, available_booking_engine=True,
        )
        night = self.range_start + timedelta(days=1)
        Booking.objects.create(
            unit=other_unit, rate_plan=self._rate_plan_for(other_unit),
            check_in=night, check_out=night + timedelta(days=1),
            guests_count=1, total_price=900, source='widget', status='pending',
        )
        # Виджет без ограничения по scope видит и other_hotel — единственный
        # занятый юнит там не блокирует дату (unit_a/unit_b всё ещё свободны).
        resp = self._get_availability()
        self.assertEqual(resp.data['unavailable_dates'], [])

        # Сузили до other_hotel — теперь единственный юнит в scope занят на эту ночь.
        scoped = self._get_availability(hotel_id=other_hotel.id)
        self.assertEqual(scoped.data['unavailable_dates'], [str(night)])

        # category_id сужает до unit_a (единственная единица с категорией).
        category_scoped = self._get_availability(category_id=self.category.id)
        self.assertEqual(category_scoped.data['unavailable_dates'], [])

    def test_empty_scope_marks_whole_range_unavailable(self):
        resp = self._get_availability(hotel_id=999999)
        self.assertEqual(resp.status_code, 200)
        expected = [
            str(self.range_start + timedelta(days=i))
            for i in range((self.range_end - self.range_start).days + 1)
        ]
        self.assertEqual(resp.data['unavailable_dates'], expected)

    def test_missing_params_400(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/availability/?date_from={self.range_start}')
        self.assertEqual(resp.status_code, 400)

    def test_date_from_after_date_to_400(self):
        resp = self._get_availability(date_from=str(self.range_end), date_to=str(self.range_start))
        self.assertEqual(resp.status_code, 400)

    def test_range_too_large_400(self):
        resp = self._get_availability(date_to=str(self.range_start + timedelta(days=400)))
        self.assertEqual(resp.status_code, 400)

    def test_invalid_date_format_400(self):
        resp = self._get_availability(date_from='30-08-2026')
        self.assertEqual(resp.status_code, 400)

    # --- mode=checkout ---

    def test_checkout_mode_requires_check_in(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={self.range_start}&date_to={self.range_end}&mode=checkout'
        )
        self.assertEqual(resp.status_code, 400)

    def test_invalid_mode_400(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={self.range_start}&date_to={self.range_end}&mode=bogus'
        )
        self.assertEqual(resp.status_code, 400)

    def test_early_checkin_param_rejected_for_checkout_mode(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={self.range_start}&date_to={self.range_end}'
            f'&mode=checkout&check_in={self.range_start}&early_checkin=true'
        )
        self.assertEqual(resp.status_code, 400)

    def test_late_checkout_param_rejected_for_checkin_mode(self):
        resp = self._get_availability(late_checkout='true')
        self.assertEqual(resp.status_code, 400)

    def test_checkout_mode_allows_checkout_on_neighbors_checkin_day(self):
        """
        Баг из промпта фронта: ночь check_in свободна, на следующий день
        заезжает другая бронь (обычная пересменка, без раннего заезда) —
        выехать в этот день можно (mode=checkout), хотя как ДАТА ЗАЕЗДА
        (mode=checkin) этот день недоступен.
        """
        my_check_in = self.range_start + timedelta(days=2)
        neighbor_check_in = my_check_in + timedelta(days=1)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=neighbor_check_in, check_out=neighbor_check_in + timedelta(days=2),
            guests_count=1, total_price=1000, source='widget', status='pending',
        )

        # Как дата заезда (mode=checkin) день соседского заезда недоступен.
        checkin_resp = self._get_availability(unit_id=self.unit_a.id)
        self.assertIn(str(neighbor_check_in), checkin_resp.data['unavailable_dates'])

        checkout_resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={my_check_in}&date_to={self.range_end}'
            f'&mode=checkout&check_in={my_check_in}&unit_id={self.unit_a.id}'
        )
        self.assertEqual(checkout_resp.status_code, 200)
        unavailable = set(checkout_resp.data['unavailable_dates'])
        self.assertNotIn(str(neighbor_check_in), unavailable)  # выехать в день соседского заезда — ОК
        self.assertIn(str(neighbor_check_in + timedelta(days=1)), unavailable)  # остаться ещё на ночь — нет

    def test_checkout_blocked_when_neighbor_has_requested_early_checkin(self):
        my_check_in = self.range_start + timedelta(days=2)
        neighbor_check_in = my_check_in + timedelta(days=1)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=neighbor_check_in, check_out=neighbor_check_in + timedelta(days=2),
            guests_count=1, total_price=1000, source='widget', status='pending',
            requested_early_checkin=True,
        )
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={my_check_in}&date_to={self.range_end}'
            f'&mode=checkout&check_in={my_check_in}&unit_id={self.unit_a.id}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(str(neighbor_check_in), resp.data['unavailable_dates'])

    def test_gap_between_bookings_respects_late_checkout_and_early_checkin_flags(self):
        """
        Прямая проверка пользовательского сценария: бронь А выезжает
        departure_day, бронь Б заезжает на следующий день (arrival_day) —
        БЕЗ каких-либо ?early_checkin/?late_checkout ФИЛЬТРОВ в запросе (это
        базовая занятость: requested_late_checkout добавляет А лишний
        занятый день — get_occupied_dates_by_unit; requested_early_checkin у
        Б создаёт конфликт на стыке — get_early_checkin_conflict_dates_by_unit,
        используется get_unavailable_checkout_dates безусловно).

        - Ни у А, ни у Б флагов нет — departure_day доступен как ЗАЕЗД
          (mode=checkin), arrival_day доступен как ВЫЕЗД для брони,
          заехавшей в departure_day (mode=checkout) — обычная пересменка.
        - У А появляется requested_late_checkout — departure_day уже
          недоступен как заезд (номер физически ещё занят).
        - У Б появляется requested_early_checkin — arrival_day уже
          недоступен как выезд для соседней брони (номер нужен раньше).
        """
        departure_day = self.range_start + timedelta(days=3)  # A.check_out
        arrival_day = departure_day + timedelta(days=1)  # B.check_in
        rate_plan = self._rate_plan_for(self.unit_a)
        booking_a = Booking.objects.create(
            unit=self.unit_a, rate_plan=rate_plan,
            check_in=departure_day - timedelta(days=2), check_out=departure_day,
            guests_count=1, total_price=2000, source='widget', status='pending',
        )
        booking_b = Booking.objects.create(
            unit=self.unit_a, rate_plan=rate_plan,
            check_in=arrival_day, check_out=arrival_day + timedelta(days=2),
            guests_count=1, total_price=2000, source='widget', status='pending',
        )

        def checkout_availability():
            resp = self.client.get(
                f'/api/widget/{self.widget.widget_key}/availability/'
                f'?date_from={arrival_day}&date_to={self.range_end}'
                f'&mode=checkout&check_in={departure_day}&unit_id={self.unit_a.id}'
            )
            self.assertEqual(resp.status_code, 200)
            return resp.data['unavailable_dates']

        # Базовый случай — оба без флагов: пересменка в обе стороны свободна.
        checkin_resp = self._get_availability(unit_id=self.unit_a.id)
        self.assertNotIn(str(departure_day), checkin_resp.data['unavailable_dates'])
        self.assertNotIn(str(arrival_day), checkout_availability())

        # А получает поздний выезд — departure_day больше не годится как заезд.
        booking_a.requested_late_checkout = True
        booking_a.save(update_fields=['requested_late_checkout'])
        checkin_resp2 = self._get_availability(unit_id=self.unit_a.id)
        self.assertIn(str(departure_day), checkin_resp2.data['unavailable_dates'])
        booking_a.requested_late_checkout = False
        booking_a.save(update_fields=['requested_late_checkout'])

        # Б получает ранний заезд — arrival_day больше не годится как выезд соседа.
        booking_b.requested_early_checkin = True
        booking_b.save(update_fields=['requested_early_checkin'])
        self.assertIn(str(arrival_day), checkout_availability())

    def test_checkin_mode_hides_dead_end_dates_with_no_reachable_checkout(self):
        """
        Баг из промпта фронта: ночь dead_end_day свободна, но следующая ночь
        занята соседней бронью с одобренным ранним заездом — единственный
        возможный выезд для брони, заехавшей в dead_end_day, это
        dead_end_day + 1, а он заблокирован конфликтом раннего заезда
        (get_early_checkin_conflict_dates_by_unit). У dead_end_day нет ни
        одной реально достижимой даты выезда — mode=checkin не должен
        показывать её доступной, иначе следующий запрос mode=checkout для
        неё вернул бы пустоту без объяснения.
        """
        dead_end_day = self.range_start + timedelta(days=2)
        neighbor_check_in = dead_end_day + timedelta(days=1)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=neighbor_check_in, check_out=neighbor_check_in + timedelta(days=2),
            guests_count=1, total_price=1000, source='widget', status='pending',
            requested_early_checkin=True,
        )
        resp = self._get_availability(unit_id=self.unit_a.id)
        self.assertEqual(resp.status_code, 200)
        unavailable = set(resp.data['unavailable_dates'])
        self.assertIn(str(dead_end_day), unavailable)
        # День раньше dead_end_day всё ещё доступен как заезд — у него есть
        # незаблокированный выезд (сам dead_end_day, ещё не в конфликте).
        self.assertNotIn(str(dead_end_day - timedelta(days=1)), unavailable)

    def test_early_checkin_filter_narrows_checkin_availability(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.early_checkin_enabled = True
        plan_a.save()
        rpu_a = RatePlanUnit.objects.get(rate_plan=plan_a, unit=self.unit_a)
        allowed_day = self.range_start + timedelta(days=3)
        set_restriction(rpu_a, allowed_day, allowed_day, early_checkin_allowed=True)

        resp = self._get_availability(early_checkin='true')
        self.assertEqual(resp.status_code, 200)
        unavailable = set(resp.data['unavailable_dates'])
        for i in range((self.range_end - self.range_start).days + 1):
            d = self.range_start + timedelta(days=i)
            if d == allowed_day:
                self.assertNotIn(str(d), unavailable)
            else:
                self.assertIn(str(d), unavailable)

    def test_early_checkin_filter_excludes_dates_with_departure_conflict(self):
        """
        availability/?mode=checkin&early_checkin=true раньше проверял только
        RatePlanRestriction.early_checkin_allowed, не учитывая, что в этот же
        день на юните уже выезжает другая бронь — is_early_checkin_allowed
        (и, соответственно, WidgetUnit.checkin_options/units/?early_checkin=
        true) всегда блокирует ранний заезд в такой день, независимо от
        requested_late_checkout у выезжающей брони. Календарь должен теперь
        совпадать с этими двумя эндпоинтами.
        """
        from rateplans.models import RatePlanUnit, set_restriction
        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.early_checkin_enabled = True
        plan_a.save()
        rpu_a = RatePlanUnit.objects.get(rate_plan=plan_a, unit=self.unit_a)
        conflict_day = self.range_start + timedelta(days=4)
        set_restriction(rpu_a, conflict_day, conflict_day, early_checkin_allowed=True)

        # Обычный выезд (без requested_late_checkout) на unit_a именно в
        # conflict_day — этого достаточно, чтобы заблокировать ранний заезд
        # новой брони на unit_a в этот день (см. is_early_checkin_allowed).
        Booking.objects.create(
            unit=self.unit_a, rate_plan=plan_a,
            check_in=conflict_day - timedelta(days=2), check_out=conflict_day,
            guests_count=1, total_price=2000, source='widget', status='pending',
        )

        resp = self._get_availability(early_checkin='true')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(str(conflict_day), resp.data['unavailable_dates'])

    def test_late_checkout_filter_narrows_checkout_availability(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.late_checkout_enabled = True
        plan_a.save()
        rpu_a = RatePlanUnit.objects.get(rate_plan=plan_a, unit=self.unit_a)
        my_check_in = self.range_start
        last_night_allowed = self.range_start + timedelta(days=2)
        set_restriction(rpu_a, last_night_allowed, last_night_allowed, late_checkout_allowed=True)

        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={my_check_in + timedelta(days=1)}&date_to={self.range_end}'
            f'&mode=checkout&check_in={my_check_in}&late_checkout=true&unit_id={self.unit_a.id}'
        )
        self.assertEqual(resp.status_code, 200)
        unavailable = set(resp.data['unavailable_dates'])
        allowed_checkout = last_night_allowed + timedelta(days=1)
        self.assertNotIn(str(allowed_checkout), unavailable)
        self.assertIn(str(allowed_checkout + timedelta(days=1)), unavailable)

    def test_late_checkout_filter_excludes_dates_with_arrival_conflict(self):
        """
        Зеркало test_early_checkin_filter_excludes_dates_with_departure_conflict:
        availability/?mode=checkout&late_checkout=true проверял только
        RatePlanRestriction.late_checkout_allowed, не учитывая, что в саму
        дату выезда на юните уже заезжает другая бронь — is_late_checkout_allowed
        блокирует поздний выезд в такой день независимо от requested_early_checkin
        у заезжающей брони (обычный, не поздний, выезд в этот день при этом
        остаётся допустим — обычная пересменка).
        """
        from rateplans.models import RatePlanUnit, set_restriction
        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.late_checkout_enabled = True
        plan_a.save()
        rpu_a = RatePlanUnit.objects.get(rate_plan=plan_a, unit=self.unit_a)
        my_check_in = self.range_start
        last_night_allowed = self.range_start + timedelta(days=2)
        set_restriction(rpu_a, last_night_allowed, last_night_allowed, late_checkout_allowed=True)
        conflict_checkout = last_night_allowed + timedelta(days=1)

        # Другая бронь заезжает именно в conflict_checkout (обычный заезд,
        # без requested_early_checkin) — обычный выезд в этот день допустим
        # (пересменка), но ПОЗДНИЙ выезд — нет (is_late_checkout_allowed).
        Booking.objects.create(
            unit=self.unit_a, rate_plan=plan_a,
            check_in=conflict_checkout, check_out=conflict_checkout + timedelta(days=2),
            guests_count=1, total_price=2000, source='widget', status='pending',
        )

        base_url = (
            f'/api/widget/{self.widget.widget_key}/availability/'
            f'?date_from={my_check_in + timedelta(days=1)}&date_to={self.range_end}'
            f'&mode=checkout&check_in={my_check_in}&unit_id={self.unit_a.id}'
        )

        # Без late_checkout=true — обычный выезд в этот день ещё доступен.
        plain_resp = self.client.get(base_url)
        self.assertEqual(plain_resp.status_code, 200)
        self.assertNotIn(str(conflict_checkout), plain_resp.data['unavailable_dates'])

        # С late_checkout=true — этот день уже недоступен из-за заезда соседа.
        late_resp = self.client.get(base_url + '&late_checkout=true')
        self.assertEqual(late_resp.status_code, 200)
        self.assertIn(str(conflict_checkout), late_resp.data['unavailable_dates'])

    def test_config_reports_early_late_checkin_availability(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/config/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data['early_checkin_available'])
        self.assertFalse(resp.data['late_checkout_available'])

        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.early_checkin_enabled = True
        plan_a.save()

        resp2 = self.client.get(f'/api/widget/{self.widget.widget_key}/config/')
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.data['early_checkin_available'])
        self.assertFalse(resp2.data['late_checkout_available'])

    def _get_units(self, **extra_params):
        params = {'start_date': str(self.range_start), 'end_date': str(self.range_start + timedelta(days=2))}
        params.update(extra_params)
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/units/?{query}')
        return resp, (resp.data['results'] if isinstance(resp.data, dict) else resp.data)

    def test_units_list_early_checkin_filter_narrows_to_units_supporting_it(self):
        """WidgetUnitFilter.early_checkin — сужает список юнитов, а не только подсказывает (checkin_options)."""
        from rateplans.models import RatePlanUnit, set_restriction
        plan_a = self._rate_plan_for(self.unit_a)
        plan_a.early_checkin_enabled = True
        plan_a.save()
        rpu_a = RatePlanUnit.objects.get(rate_plan=plan_a, unit=self.unit_a)
        set_restriction(rpu_a, self.range_start, self.range_start, early_checkin_allowed=True)

        resp, results = self._get_units(early_checkin='true')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({u['id'] for u in results}, {self.unit_a.id})

        # Без флага — оба юнита области виджета видны как обычно.
        _resp, all_results = self._get_units()
        self.assertEqual({u['id'] for u in all_results}, {self.unit_a.id, self.unit_b.id})

    def test_units_list_late_checkout_filter_narrows_to_units_supporting_it(self):
        from rateplans.models import RatePlanUnit, set_restriction
        plan_b = self._rate_plan_for(self.unit_b)
        plan_b.late_checkout_enabled = True
        plan_b.save()
        rpu_b = RatePlanUnit.objects.get(rate_plan=plan_b, unit=self.unit_b)
        end_date = self.range_start + timedelta(days=2)
        last_night = end_date - timedelta(days=1)
        set_restriction(rpu_b, last_night, last_night, late_checkout_allowed=True)

        resp, results = self._get_units(late_checkout='true')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({u['id'] for u in results}, {self.unit_b.id})

    def test_units_list_early_checkin_filter_requires_start_and_end_date(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/units/?early_checkin=true')
        self.assertEqual(resp.status_code, 400)

    def test_units_list_excludes_unit_with_early_checkin_conflict_on_search_end_date(self):
        """
        Баг из промпта фронта: бронь на unit_a заезжает в conflict_day с
        одобренным requested_early_checkin — номер физически занят раньше
        стандартного часа заезда в этот день. Поиск, чей end_date совпадает
        с этим check_in, не должен включать unit_a в результаты — наивое
        пересечение интервалов (check_in__lt=end_date, check_out__gt=start_date)
        это пропускало, т.к. end_date(поиска)==check_in(брони) само по себе
        не считается пересечением интервалов.
        """
        conflict_day = self.range_start + timedelta(days=2)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=conflict_day, check_out=conflict_day + timedelta(days=2),
            guests_count=1, total_price=1000, source='widget', status='pending',
            requested_early_checkin=True,
        )
        resp, results = self._get_units(
            start_date=str(conflict_day - timedelta(days=1)), end_date=str(conflict_day),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({u['id'] for u in results}, {self.unit_b.id})

    def test_units_list_excludes_unit_with_late_checkout_conflict_on_search_start_date(self):
        """Зеркало: requested_late_checkout соседней брони, выехавшей в start_date поиска."""
        conflict_day = self.range_start + timedelta(days=2)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=conflict_day - timedelta(days=2), check_out=conflict_day,
            guests_count=1, total_price=1000, source='widget', status='pending',
            requested_late_checkout=True,
        )
        resp, results = self._get_units(
            start_date=str(conflict_day), end_date=str(conflict_day + timedelta(days=1)),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({u['id'] for u in results}, {self.unit_b.id})

    def test_units_list_allows_ordinary_handover_without_flags(self):
        """Обычная пересменка (без флагов) не блокирует ни заезд, ни выезд в этот день."""
        handover_day = self.range_start + timedelta(days=2)
        Booking.objects.create(
            unit=self.unit_a, rate_plan=self._rate_plan_for(self.unit_a),
            check_in=handover_day, check_out=handover_day + timedelta(days=2),
            guests_count=1, total_price=1000, source='widget', status='pending',
        )
        resp, results = self._get_units(
            start_date=str(handover_day - timedelta(days=1)), end_date=str(handover_day),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({u['id'] for u in results}, {self.unit_a.id, self.unit_b.id})


class WidgetServicesTests(APITestCase):
    def setUp(self):
        cache.clear()
        from services.models import Service
        from units.models import UnitService

        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_services_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Widget Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=2, is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Test Widget')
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
            f'/api/widget/{self.widget.widget_key}/units/'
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
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        services = results[0]['services']
        included_names = [s['name'] for s in services['included']]
        self.assertIn('Спа', included_names)

    def test_booking_with_additional_service_increases_total_price(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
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

    def test_booking_with_category_only_service_is_accepted(self):
        """
        Услуга подключена только к КАТЕГОРИИ юнита (не напрямую к юниту,
        через новый CategoryService) — всё равно доступна как доп. опция
        при бронировании через виджет, см. services.utils.get_effective_unit_services.
        """
        from services.models import Service
        from units.models import UnitCategory, CategoryService
        category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit.category = category
        self.unit.save(update_fields=['category'])
        breakfast = Service.objects.create(user=self.owner, name='Завтрак', price=300)
        CategoryService.objects.create(category=category, service=breakfast, is_available=True)

        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 1,
            'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'category_service@test.local', 'phone': '+79990000020',
            'additional_service_ids': [breakfast.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertTrue(booking.booking_services.filter(service=breakfast).exists())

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
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        options = results[0]['checkin_options']
        self.assertTrue(options['early_checkin']['available'])
        self.assertEqual(float(options['early_checkin']['estimated_fee']), 500.0)

    def test_unit_list_shows_no_guarantee_notice_by_default(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertIsNone(results[0]['guarantee_notice'])
        self.assertEqual(results[0]['service_fee_amount'], '0')  # владелец без активной комиссии

    def test_unit_list_shows_guarantee_notice_as_informational_deposit(self):
        """
        Гарантия тарифа больше не оплачивается через провайдер — это только
        уведомление, что гость внесёт эту сумму лично владельцу при
        подтверждении, service_fee_amount при этом не меняется.
        """
        self.rate_plan.guarantee_type = 'prepayment'
        self.rate_plan.guarantee_prepayment_type = 'percent'
        self.rate_plan.guarantee_prepayment_percent_base = 'total'
        self.rate_plan.guarantee_prepayment_percent = 40
        self.rate_plan.save()

        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?hotel_id={self.hotel.id}&start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        notice = results[0]['guarantee_notice']
        self.assertEqual(notice['required'], True)
        # 3 ночи * 1000 = 3000, 40% = 1200
        self.assertEqual(float(notice['amount']), 1200.0)
        self.assertEqual(results[0]['service_fee_amount'], '0')


class WidgetMultipleRatePlansTests(APITestCase):
    """
    WidgetUnitSerializer.rate_plan/eligible_rate_plans + ?rate_plan_id= —
    выбор конкретного тарифа вместо молчаливого "самого дешёвого", и
    consistency между ним и остальными полями (price_for_period/services/...).
    """

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('multi_rate_plan_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Widget Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=2, is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Test Widget')
        self.check_in = date.today() + timedelta(days=20)
        self.check_out = self.check_in + timedelta(days=3)
        # Два независимых тарифа на один и тот же юнит, оба продают на одни
        # и те же даты — гость должен видеть оба через eligible_rate_plans.
        self.cheap_plan = make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1000,
            name='Standard', available_booking_engine=True,
        )
        self.expensive_plan = make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1500,
            name='Flexible', available_booking_engine=True,
        )

    def _get_unit_list(self, **extra_params):
        params = {'hotel_id': self.hotel.id, 'start_date': str(self.check_in), 'end_date': str(self.check_out)}
        params.update(extra_params)
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/units/?{query}')
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        return resp, results[0] if results else None

    def test_eligible_rate_plans_lists_all_with_prices(self):
        resp, unit_data = self._get_unit_list()
        self.assertEqual(resp.status_code, 200)
        by_name = {rp['name']: rp for rp in unit_data['eligible_rate_plans']}
        self.assertEqual(set(by_name), {'Standard', 'Flexible'})
        self.assertEqual(by_name['Standard']['price_for_period'], '3000.00')
        self.assertEqual(by_name['Flexible']['price_for_period'], '4500.00')

    def test_default_rate_plan_is_cheapest_and_matches_price_for_period(self):
        _resp, unit_data = self._get_unit_list()
        self.assertEqual(unit_data['rate_plan']['name'], 'Standard')
        self.assertEqual(unit_data['rate_plan']['id'], self.cheap_plan.id)
        self.assertEqual(unit_data['price_for_period'], '3000.00')

    def test_explicit_rate_plan_id_overrides_default_and_stays_consistent(self):
        _resp, unit_data = self._get_unit_list(rate_plan_id=self.expensive_plan.id)
        self.assertEqual(unit_data['rate_plan']['id'], self.expensive_plan.id)
        self.assertEqual(unit_data['rate_plan']['name'], 'Flexible')
        # price_for_period/service_fee_amount должны считаться по ЭТОМУ тарифу, не по дешёвому.
        self.assertEqual(unit_data['price_for_period'], '4500.00')

    def test_rate_plan_id_not_in_eligible_returns_null_not_500(self):
        other_unit = Unit.objects.create(hotel=self.hotel, name='Other', adult_capacity=2, is_active=True)
        foreign_plan = make_rate_plan_with_price(
            self.owner, other_unit, self.check_in, self.check_out, 700,
            name='Foreign', available_booking_engine=True,
        )
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/{self.unit.id}/'
            f'?start_date={self.check_in}&end_date={self.check_out}&rate_plan_id={foreign_plan.id}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.data['rate_plan'])
        self.assertIsNone(resp.data['price_for_period'])

    def test_rate_plan_id_non_numeric_returns_null_not_500(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/{self.unit.id}/'
            f'?start_date={self.check_in}&end_date={self.check_out}&rate_plan_id=not-a-number'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.data['rate_plan'])

    def test_unit_detail_view_supports_rate_plan_id_too(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/{self.unit.id}/'
            f'?start_date={self.check_in}&end_date={self.check_out}&rate_plan_id={self.expensive_plan.id}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['rate_plan']['id'], self.expensive_plan.id)
        self.assertEqual(resp.data['price_for_period'], '4500.00')

    def test_booking_create_without_rate_plan_id_keeps_cheapest_default(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id, 'check_in': str(self.check_in), 'check_out': str(self.check_out),
            'guests_count': 1, 'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'default_plan@test.local', 'phone': '+79990000030',
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.rate_plan_id, self.cheap_plan.id)
        self.assertEqual(booking.total_price, Decimal('3000'))

    def test_booking_create_with_explicit_rate_plan_id_uses_it(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id, 'check_in': str(self.check_in), 'check_out': str(self.check_out),
            'guests_count': 1, 'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'explicit_plan@test.local', 'phone': '+79990000031',
            'rate_plan_id': self.expensive_plan.id,
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.rate_plan_id, self.expensive_plan.id)
        self.assertEqual(booking.total_price, Decimal('4500'))

    def test_booking_create_with_ineligible_rate_plan_id_rejected(self):
        other_unit = Unit.objects.create(hotel=self.hotel, name='Other2', adult_capacity=2, is_active=True)
        foreign_plan = make_rate_plan_with_price(
            self.owner, other_unit, self.check_in, self.check_out, 700,
            name='Foreign2', available_booking_engine=True,
        )
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id, 'check_in': str(self.check_in), 'check_out': str(self.check_out),
            'guests_count': 1, 'first_name': 'Ivan', 'last_name': 'Petrov',
            'email': 'bad_plan@test.local', 'phone': '+79990000032',
            'rate_plan_id': foreign_plan.id,
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn('rate_plan_id', resp.data)


class WidgetConfigCrudTests(APITestCase):
    """Владельческий CRUD /api/v1/widget-configs/ — владелец пишет, менеджер только читает."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_crud_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'widget_crud_manager')

    def test_owner_creates_widget(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/widget-configs/', data={'name': 'My Widget', 'widget_type': 'booking'})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(resp.data['widget_key'])
        widget = Widget.objects.get(id=resp.data['id'])
        self.assertEqual(widget.user_id, self.owner.id)

    def test_manager_can_list_but_not_create(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))
        list_resp = self.client.get('/api/v1/widget-configs/')
        self.assertEqual(list_resp.status_code, 200)

        create_resp = self.client.post('/api/v1/widget-configs/', data={'name': 'Manager Widget'})
        self.assertEqual(create_resp.status_code, 403)

    def test_manager_sees_owner_widgets(self):
        Widget.objects.create(user=self.owner, name='Owner Widget')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))
        resp = self.client.get('/api/v1/widget-configs/')
        self.assertEqual(resp.status_code, 200)
        names = [w['name'] for w in resp.data['results']] if isinstance(resp.data, dict) else [w['name'] for w in resp.data]
        self.assertIn('Owner Widget', names)

    def test_regenerate_key_invalidates_old_key(self):
        widget = Widget.objects.create(user=self.owner, name='Owner Widget')
        old_key = widget.widget_key
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post(f'/api/v1/widget-configs/{widget.id}/regenerate_key/')
        self.assertEqual(resp.status_code, 200, resp.data)
        new_key = resp.data['widget_key']
        self.assertNotEqual(old_key, new_key)

        self.assertEqual(self.client.get(f'/api/widget/{old_key}/hotels/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/widget/{new_key}/hotels/').status_code, 200)

    def test_embed_code_contains_widget_key(self):
        widget = Widget.objects.create(user=self.owner, name='Owner Widget')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.get(f'/api/v1/widget-configs/{widget.id}/embed_code/')
        self.assertEqual(resp.status_code, 200)
        self.assertIn(widget.widget_key, resp.data['embed_code'])

    def test_embed_code_for_button_widget_is_script_only(self):
        widget = Widget.objects.create(user=self.owner, name='Button Widget', widget_type='button')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.get(f'/api/v1/widget-configs/{widget.id}/embed_code/')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('<div', resp.data['embed_code'])
        self.assertIn(f'data-innos-button-key="{widget.widget_key}"', resp.data['embed_code'])

    def test_theme_rejects_unknown_key(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/widget-configs/', data={
            'name': 'Themed', 'theme': {'nonsense_key': 'x'},
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_theme_rejects_invalid_hex_color(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/widget-configs/', data={
            'name': 'Themed', 'theme': {'button': {'background_color': 'not-a-color'}},
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_filter_widget_type_in(self):
        Widget.objects.create(user=self.owner, name='Booking', widget_type='booking')
        Widget.objects.create(user=self.owner, name='Catalog', widget_type='catalog')
        Widget.objects.create(user=self.owner, name='Button', widget_type='button')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.get('/api/v1/widget-configs/?widget_type__in=booking,catalog')
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        names = {w['name'] for w in results}
        self.assertEqual(names, {'Booking', 'Catalog'})

    def test_theme_accepts_partial_override_and_merges_with_defaults(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/widget-configs/', data={
            'name': 'Themed', 'theme': {'button': {'background_color': '#123456'}},
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['effective_theme']['button']['background_color'], '#123456')
        self.assertEqual(resp.data['effective_theme']['button']['border_radius'], 8)  # дефолт
        self.assertEqual(resp.data['effective_theme']['container']['border_radius'], 8)  # незатронутый раздел


class WidgetTariffLimitTests(APITestCase):
    """Лимит виджетов — по тарифу владельца, как max_hotels/max_units/max_sales_channels."""

    def test_limit_allows_up_to_max_then_rejects(self):
        tariff = make_tariff('__widget_limit_test__', max_widgets=1)
        owner = create_active_user('widget_limit_owner', tariff=tariff)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))

        r1 = self.client.post('/api/v1/widget-configs/', data={'name': 'Widget A'})
        self.assertEqual(r1.status_code, 201, r1.data)

        r2 = self.client.post('/api/v1/widget-configs/', data={'name': 'Widget B'})
        self.assertEqual(r2.status_code, 400, r2.data)

    def test_trial_tariff_allows_widgets_by_default(self):
        """Дефолт max_widgets=1 на модели — в отличие от max_sales_channels/max_managers (default=0)."""
        owner = create_active_user('widget_limit_trial', tariff=make_trial_tariff())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))
        resp = self.client.post('/api/v1/widget-configs/', data={'name': 'Trial Widget'})
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_button_widgets_excluded_from_limit(self):
        """widget_type='button' — ключ сайта для точечных кнопок, не считается полноценным виджетом."""
        tariff = make_tariff('__widget_limit_button_test__', max_widgets=1)
        owner = create_active_user('widget_limit_button_owner', tariff=tariff)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))

        for _ in range(3):
            resp = self.client.post('/api/v1/widget-configs/', data={'name': 'Button', 'widget_type': 'button'})
            self.assertEqual(resp.status_code, 201, resp.data)

        r_booking = self.client.post('/api/v1/widget-configs/', data={'name': 'Booking Widget'})
        self.assertEqual(r_booking.status_code, 201, r_booking.data)

        r_over_limit = self.client.post('/api/v1/widget-configs/', data={'name': 'Second Real Widget'})
        self.assertEqual(r_over_limit.status_code, 400, r_over_limit.data)


class WidgetPublicConfigTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_public_config_owner', tariff=self.trial)
        self.widget = Widget.objects.create(
            user=self.owner, name='Styled', widget_type='catalog',
            theme={'button': {'background_color': '#123456'}},
        )

    def test_public_config_returns_merged_theme(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/config/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['widget_type'], 'catalog')
        self.assertEqual(resp.data['theme']['button']['background_color'], '#123456')
        self.assertEqual(resp.data['theme']['container']['border_radius'], 8)


class WidgetScopeTests(APITestCase):
    """Виджет, ограниченный конкретными отелями/юнитами/категориями, не отдаёт объекты вне scope."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_scope_owner', tariff=self.trial)
        self.hotel_a = Hotel.objects.create(
            user=self.owner, name='Hotel A', address='A', city='C', country='C', is_active=True
        )
        self.hotel_b = Hotel.objects.create(
            user=self.owner, name='Hotel B', address='B', city='C', country='C', is_active=True
        )
        self.category_a = UnitCategory.objects.create(hotel=self.hotel_a, name='Standard')
        self.unit_a = Unit.objects.create(hotel=self.hotel_a, category=self.category_a, name='Room A', is_active=True)
        self.unit_b = Unit.objects.create(hotel=self.hotel_b, name='Room B', is_active=True)

    def test_widget_scoped_to_single_hotel(self):
        widget = Widget.objects.create(user=self.owner, name='Hotel A widget')
        widget.hotels.add(self.hotel_a)

        hotels_resp = self.client.get(f'/api/widget/{widget.widget_key}/hotels/')
        names = [h['name'] for h in hotels_resp.data]
        self.assertIn('Hotel A', names)
        self.assertNotIn('Hotel B', names)

        units_resp = self.client.get(f'/api/widget/{widget.widget_key}/units/')
        results = units_resp.data['results'] if isinstance(units_resp.data, dict) else units_resp.data
        unit_ids = [u['id'] for u in results]
        self.assertIn(self.unit_a.id, unit_ids)
        self.assertNotIn(self.unit_b.id, unit_ids)

        detail_other = self.client.get(f'/api/widget/{widget.widget_key}/units/{self.unit_b.id}/')
        self.assertEqual(detail_other.status_code, 404)

    def test_widget_scoped_to_category(self):
        widget = Widget.objects.create(user=self.owner, name='Category widget')
        widget.categories.add(self.category_a)

        units_resp = self.client.get(f'/api/widget/{widget.widget_key}/units/')
        results = units_resp.data['results'] if isinstance(units_resp.data, dict) else units_resp.data
        unit_ids = [u['id'] for u in results]
        self.assertEqual(unit_ids, [self.unit_a.id])

        hotels_resp = self.client.get(f'/api/widget/{widget.widget_key}/hotels/')
        names = [h['name'] for h in hotels_resp.data]
        self.assertEqual(names, ['Hotel A'])

    def test_widget_without_scope_sees_everything(self):
        widget = Widget.objects.create(user=self.owner, name='Unscoped')
        hotels_resp = self.client.get(f'/api/widget/{widget.widget_key}/hotels/')
        names = {h['name'] for h in hotels_resp.data}
        self.assertEqual(names, {'Hotel A', 'Hotel B'})

    def test_unit_category_name_reflects_assigned_category(self):
        widget = Widget.objects.create(user=self.owner, name='Unscoped')
        units_resp = self.client.get(f'/api/widget/{widget.widget_key}/units/')
        results = units_resp.data['results'] if isinstance(units_resp.data, dict) else units_resp.data
        by_id = {u['id']: u for u in results}
        self.assertEqual(by_id[self.unit_a.id]['category_name'], 'Standard')
        self.assertIsNone(by_id[self.unit_b.id]['category_name'])

    def test_effective_description_falls_back_to_category_when_unit_description_empty(self):
        self.category_a.description = 'Описание категории Standard'
        self.category_a.save(update_fields=['description'])
        self.unit_a.description = ''
        self.unit_a.save(update_fields=['description'])

        widget = Widget.objects.create(user=self.owner, name='Unscoped')
        resp = self.client.get(f'/api/widget/{widget.widget_key}/units/{self.unit_a.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['description'], '')
        self.assertEqual(resp.data['effective_description'], 'Описание категории Standard')

    def test_effective_description_prefers_own_description_over_category(self):
        self.category_a.description = 'Описание категории Standard'
        self.category_a.save(update_fields=['description'])
        self.unit_a.description = 'Своё описание юнита'
        self.unit_a.save(update_fields=['description'])

        widget = Widget.objects.create(user=self.owner, name='Unscoped')
        resp = self.client.get(f'/api/widget/{widget.widget_key}/units/{self.unit_a.id}/')
        self.assertEqual(resp.data['effective_description'], 'Своё описание юнита')

    def test_effective_description_null_when_neither_unit_nor_category_has_it(self):
        widget = Widget.objects.create(user=self.owner, name='Unscoped')
        resp = self.client.get(f'/api/widget/{widget.widget_key}/units/{self.unit_b.id}/')  # без категории
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.data['effective_description'])


class WidgetCatalogTypeBookingTests(APITestCase):
    """widget_type — подсказка фронту про UI-режим, не ограничение бэкенда: catalog тоже бронирует."""

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_catalog_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='Catalog Hotel', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=2, is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Catalog Widget', widget_type='catalog')
        self.check_in = date.today() + timedelta(days=20)
        self.check_out = self.check_in + timedelta(days=3)
        make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1000,
            available_booking_engine=True,
        )

    def test_catalog_widget_creates_booking(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 1,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
        })
        self.assertEqual(resp.status_code, 201, resp.data)


class WidgetAllowedDomainsTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_domains_owner', tariff=self.trial)
        self.widget = Widget.objects.create(
            user=self.owner, name='Restricted', allowed_domains=['hotel-site.example', '*.chain.example'],
        )

    def test_no_origin_header_rejected_when_restricted(self):
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/hotels/')
        self.assertEqual(resp.status_code, 403)

    def test_mismatched_origin_rejected(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/hotels/', HTTP_ORIGIN='https://evil.example'
        )
        self.assertEqual(resp.status_code, 403)

    def test_exact_domain_allowed(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/hotels/', HTTP_ORIGIN='https://hotel-site.example'
        )
        self.assertEqual(resp.status_code, 200)

    def test_wildcard_subdomain_allowed(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/hotels/', HTTP_ORIGIN='https://booking.chain.example'
        )
        self.assertEqual(resp.status_code, 200)

    def test_empty_allowed_domains_does_not_restrict(self):
        open_widget = Widget.objects.create(user=self.owner, name='Open')
        resp = self.client.get(
            f'/api/widget/{open_widget.widget_key}/hotels/', HTTP_ORIGIN='https://anything.example'
        )
        self.assertEqual(resp.status_code, 200)


class WidgetChildPricingVisibilityTests(APITestCase):
    """WidgetUnitSerializer.child_pricing — embed-скрипт узнаёт, показывать ли "Добавить ребёнка"."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_child_pricing_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True,
            child_price_age_from=3, child_price_age_to=10,  # 0-2 бесплатно (неявно), 3-10 по детской цене
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', is_active=True)
        self.widget = Widget.objects.create(user=self.owner, name='Widget')
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)

    def _get_unit_result(self):
        resp = self.client.get(
            f'/api/widget/{self.widget.widget_key}/units/'
            f'?start_date={self.check_in}&end_date={self.check_out}'
        )
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        return results[0]

    def test_disabled_when_rate_plan_does_not_support_child_pricing(self):
        rate_plan = make_rate_plan(self.owner, self.unit, available_booking_engine=True, use_child_pricing=False)
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        result = self._get_unit_result()
        self.assertEqual(result['child_pricing'], {'enabled': False})

    def test_enabled_returns_effective_settings(self):
        rate_plan = make_rate_plan(
            self.owner, self.unit, available_booking_engine=True,
            pricing_mode='per_guest', use_child_pricing=True,
        )
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000, child_price=300)
        result = self._get_unit_result()
        self.assertEqual(result['child_pricing'], {
            'enabled': True, 'price_age_from': 3, 'price_age_to': 10, 'max_child_age': 10,
        })

    def test_disabled_without_start_end_dates(self):
        rate_plan = make_rate_plan(
            self.owner, self.unit, available_booking_engine=True,
            pricing_mode='per_guest', use_child_pricing=True,
        )
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000, child_price=300)
        resp = self.client.get(f'/api/widget/{self.widget.widget_key}/units/')
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(results[0]['child_pricing'], {'enabled': False})


class WidgetTypeSpecificFieldsNormalizationTests(APITestCase):
    """Widget._normalize_type_specific_fields — параметры другого типа молча сбрасываются, не валидируются."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_normalize_owner', tariff=self.trial)

    def test_catalog_widget_resets_booking_only_fields(self):
        widget = Widget.objects.create(
            user=self.owner, name='Catalog', widget_type='catalog',
            search_button_text='Кастомный текст', layout='vertical', layout_breakpoint=1024,
        )
        widget.refresh_from_db()
        self.assertEqual(widget.search_button_text, 'Показать наличие')
        self.assertEqual(widget.layout, 'horizontal')
        self.assertEqual(widget.layout_breakpoint, 768)

    def test_booking_widget_resets_catalog_only_fields(self):
        widget = Widget.objects.create(
            user=self.owner, name='Booking', widget_type='booking',
            catalog_cards_per_slide=6,
        )
        widget.refresh_from_db()
        self.assertEqual(widget.catalog_cards_per_slide, 3)

    def test_switching_type_resets_now_inapplicable_fields(self):
        widget = Widget.objects.create(
            user=self.owner, name='Switchable', widget_type='booking', layout='vertical',
        )
        widget.widget_type = 'catalog'
        widget.catalog_cards_per_slide = 5
        widget.save()
        widget.refresh_from_db()
        self.assertEqual(widget.layout, 'horizontal')
        self.assertEqual(widget.catalog_cards_per_slide, 5)

    def test_button_widget_resets_all_type_specific_fields(self):
        widget = Widget.objects.create(
            user=self.owner, name='Button', widget_type='button',
            search_button_text='Кастомный текст', layout='vertical', layout_breakpoint=1024,
            catalog_cards_per_slide=6,
        )
        widget.refresh_from_db()
        self.assertEqual(widget.search_button_text, 'Показать наличие')
        self.assertEqual(widget.layout, 'horizontal')
        self.assertEqual(widget.layout_breakpoint, 768)
        self.assertEqual(widget.catalog_cards_per_slide, 3)


class WidgetLanguageTests(APITestCase):
    """_get_widget активирует язык: ?lang= в приоритете, иначе widget.default_language."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('widget_lang_owner', tariff=self.trial)
        self.widget = Widget.objects.create(user=self.owner, name='Lang', default_language='en')

    def test_lang_query_param_overrides_default(self):
        from django.utils import translation
        self.client.get(f'/api/widget/{self.widget.widget_key}/config/?lang=ru')
        self.assertEqual(translation.get_language(), 'ru')

    def test_falls_back_to_widget_default_language(self):
        from django.utils import translation
        self.client.get(f'/api/widget/{self.widget.widget_key}/config/')
        self.assertEqual(translation.get_language(), 'en')

    def test_invalid_lang_param_falls_back_to_widget_default(self):
        from django.utils import translation
        self.client.get(f'/api/widget/{self.widget.widget_key}/config/?lang=xx')
        self.assertEqual(translation.get_language(), 'en')
