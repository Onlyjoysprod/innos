import json
from datetime import date, timedelta
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import (
    make_trial_tariff, create_active_user, create_manager_user, make_rate_plan, make_rate_plan_with_price,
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
                commission_percent=0, commission_fixed=0, handler_class=''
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

    def test_pay_and_webhook_moves_booking_to_pending_not_confirmed(self):
        """
        Сервисный сбор — не оплата проживания: успешный платёж снимает
        awaiting_payment, но переводит бронь в pending (не confirmed).
        total_price остаётся полной (рэковой) ценой — сбор в неё входит, не
        вычитается; paid_amount при этом строго про manual (тут его нет — 0),
        оплаченный сбор виден отдельно в get_service_fee_paid_amount(), а
        amount_due (total_price минус ОБЕ части) всё равно уменьшается на
        сумму сбора.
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

        webhook_resp = self.client.post(
            f'/api/payments/webhook/{self.provider.slug}/',
            data=json.dumps({'external_id': payment.external_id, 'status': 'paid'}),
            content_type='application/json',
        )
        self.assertEqual(webhook_resp.status_code, 200)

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

    def test_theme_accepts_partial_override_and_merges_with_defaults(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/widget-configs/', data={
            'name': 'Themed', 'theme': {'button': {'background_color': '#123456'}},
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['effective_theme']['button']['background_color'], '#123456')
        self.assertEqual(resp.data['effective_theme']['button']['border_radius'], 8)  # дефолт
        self.assertEqual(resp.data['effective_theme']['container']['border_radius'], 8)  # незатронутый раздел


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
            catalog_columns=6, catalog_rows=10,
        )
        widget.refresh_from_db()
        self.assertEqual(widget.catalog_columns, 3)
        self.assertEqual(widget.catalog_rows, 3)

    def test_switching_type_resets_now_inapplicable_fields(self):
        widget = Widget.objects.create(
            user=self.owner, name='Switchable', widget_type='booking', layout='vertical',
        )
        widget.widget_type = 'catalog'
        widget.catalog_columns = 5
        widget.save()
        widget.refresh_from_db()
        self.assertEqual(widget.layout, 'horizontal')
        self.assertEqual(widget.catalog_columns, 5)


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
