from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import (
    make_trial_tariff, create_active_user, make_rate_plan, add_rate_plan_period, make_rate_plan_with_price,
)
from hotels.models import Hotel
from units.models import Unit
from bookings.models import Guest, Booking, BookingGuest
from payments.models import Payment, PaymentProvider


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class GuestOwnershipTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user_a = create_active_user('guest_owner_a', tariff=self.trial)
        self.user_b = create_active_user('guest_owner_b', tariff=self.trial)

    def test_guest_visible_to_creator_immediately_standalone(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'John', 'last_name': 'Doe', 'email': 'jd@test.local', 'phone': '+79990000000'
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        guest_id = resp.data['id']

        detail = self.client.get(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(detail.status_code, 200)

    def test_guest_delete_blocked_while_attached_to_booking(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        hotel = Hotel.objects.create(user=self.user_a, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user_a, unit, '2026-09-01', '2026-09-05', 1000)

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'al2@test.local', 'phone': '+79990000000'
        }, format='json')
        guest_id = guest_resp.data['id']

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)

        del_resp = self.client.delete(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(del_resp.status_code, 400, del_resp.data)
        self.assertTrue(Guest.objects.filter(id=guest_id).exists())

        booking_id = booking_resp.data['id']
        self.client.delete(f'/api/v1/bookings/{booking_id}/')
        del_resp = self.client.delete(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(del_resp.status_code, 204, del_resp.data)

    def test_guest_not_visible_to_other_user(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'John', 'last_name': 'Doe', 'email': 'jd2@test.local', 'phone': '+79990000000'
        }, format='json')
        guest_id = resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        detail = self.client.get(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(detail.status_code, 404)

    def test_guest_still_visible_after_booking_deleted(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        hotel = Hotel.objects.create(user=self.user_a, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user_a, unit, '2026-09-01', '2026-09-05', 1000)

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'al@test.local', 'phone': '+79990000000'
        }, format='json')
        guest_id = guest_resp.data['id']

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)
        booking_id = booking_resp.data['id']

        del_resp = self.client.delete(f'/api/v1/bookings/{booking_id}/')
        self.assertEqual(del_resp.status_code, 204)

        detail = self.client.get(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(detail.status_code, 200)

    def test_cannot_attach_foreign_guest_to_own_booking(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        foreign_guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Foreign', 'last_name': 'Guest', 'email': 'fg@test.local', 'phone': '+79990000000'
        }, format='json')
        foreign_guest_id = foreign_guest_resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        hotel = Hotel.objects.create(user=self.user_b, name='H2', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R2', adult_capacity=2)

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'guests': [{'guest_id': foreign_guest_id}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 400)

    def test_add_guest_action_rejects_foreign_guest(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        hotel = Hotel.objects.create(user=self.user_a, name='H3', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R3', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user_a, unit, '2026-10-01', '2026-10-05', 1000)
        own_guest = self.client.post('/api/v1/guests/', data={
            'first_name': 'Main', 'last_name': 'Guest', 'email': 'mg@test.local', 'phone': '+79990000000'
        }, format='json').data
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': own_guest['id']}],
            'check_in': '2026-10-01', 'check_out': '2026-10-05', 'guests_count': 1,
        }, format='json')
        booking_id = booking_resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        foreign_guest = Guest.objects.create(
            created_by=self.user_b, first_name='F', last_name='G', email='fg2@test.local', phone='+79990000000'
        )

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        resp = self.client.post(f'/api/v1/bookings/{booking_id}/add_guest/', data={'guest_id': foreign_guest.id}, format='json')
        self.assertEqual(resp.status_code, 400)


class PriceCoverageTests(APITestCase):
    """Единица должна явно продаваться по тарифу (иметь RatePlanPeriod) на весь период — иначе бронь 0₽ недопустима."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('pricer', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+79990000000'
        }, format='json')
        return resp.data['id']

    def test_booking_rejected_without_rate_plan(self):
        guest_id = self._guest('g0@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('rate_plan', str(resp.data))

    def test_booking_rejected_when_no_price_at_all(self):
        rate_plan = make_rate_plan(self.user, self.unit)
        guest_id = self._guest('g1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('не продаётся', str(resp.data))

    def test_booking_rejected_when_partially_priced(self):
        rate_plan = make_rate_plan(self.user, self.unit)
        add_rate_plan_period(rate_plan, self.unit, '2026-08-01', '2026-08-02', price=1000)
        guest_id = self._guest('g2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_booking_accepted_when_fully_covered_by_multiple_ranges(self):
        rate_plan = make_rate_plan(self.user, self.unit)
        add_rate_plan_period(rate_plan, self.unit, '2026-08-01', '2026-08-02', price=5000)
        add_rate_plan_period(rate_plan, self.unit, '2026-08-03', '2026-08-04', price=6000)
        guest_id = self._guest('g3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(float(resp.data['total_price']), 22000.0)

    def test_direct_orm_creation_also_blocked_without_price(self):
        """Модельный clean() — страховка и для создания в обход API (ORM/admin/сид-скрипты)."""
        from django.core.exceptions import ValidationError
        from bookings.models import Booking

        guest = Guest.objects.create(
            created_by=self.user, first_name='X', last_name='Y', email='xy@test.local', phone='+79990000000'
        )
        with self.assertRaises(ValidationError):
            Booking.objects.create(
                unit=self.unit, check_in='2026-08-01', check_out='2026-08-05', guests_count=1
            )


class ManualBookingTests(APITestCase):
    """Ручная бронь — цена своя (или от тарифа со скидкой), оплата мимо сервиса, опционально комиссия платформы."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('manual_booking_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+79990000000'
        }, format='json')
        return resp.data['id']

    def test_manual_booking_without_price_coverage_succeeds_with_explicit_total_price(self):
        # Тарифа нет вовсе — обычная бронь была бы отклонена, ручная без rate_plan — нет.
        guest_id = self._guest('manual1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '12345.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['total_price'], '12345.00')

    def test_manual_booking_without_payment_type_creates_no_payment(self):
        """payment_type не передан — бронь стартует без платежа (amount_due = total_price)."""
        guest_id = self._guest('manual_no_payment_type@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '1000.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(float(resp.data['amount_due']), 1000.0)
        self.assertEqual(float(resp.data['paid_amount']), 0.0)

        from payments.models import Payment
        self.assertFalse(Payment.objects.filter(booking_id=resp.data['id']).exists())

    def test_manual_booking_without_total_price_rejected(self):
        guest_id = self._guest('manual2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_manual_booking_with_rate_plan_and_discount(self):
        """Скидка/наценка на ручной брони — считается от цены тарифа, фиксируется и на брони, и в платеже."""
        rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-05', 1000)
        guest_id = self._guest('manual_discount@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'price_adjustment_type': 'percent', 'price_adjustment_value': '10', 'payment_type': 'full',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 ночи * 1000 = 4000, минус 10% скидки = 3600
        self.assertEqual(float(resp.data['total_price']), 3600.0)
        self.assertEqual(resp.data['price_adjustment_value'], '10.00')

        from payments.models import Payment
        payment = Payment.objects.get(user=self.user, payment_type='manual')
        self.assertEqual(payment.price_adjustment_value, 10)
        self.assertEqual(payment.base_amount, 4000)
        self.assertEqual(payment.amount, 3600)

    def test_manual_booking_with_deposit_payment_type_charges_guarantee_amount(self):
        """payment_type=deposit — сумма Payment по гарантии тарифа, остаток виден через amount_due."""
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            guarantee_type='prepayment', guarantee_prepayment_type='percent',
            guarantee_prepayment_percent_base='total', guarantee_prepayment_percent=25,
        )
        guest_id = self._guest('manual_deposit@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'payment_type': 'deposit',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 ночи * 1000 = 4000, 25% предоплата = 1000
        self.assertEqual(float(resp.data['total_price']), 4000.0)
        self.assertEqual(float(resp.data['paid_amount']), 1000.0)
        self.assertEqual(float(resp.data['amount_due']), 3000.0)

        booking_id = resp.data['id']
        pay_resp = self.client.post(f'/api/v1/bookings/{booking_id}/record_manual_payment/')
        self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
        self.assertEqual(float(pay_resp.data['amount']), 3000.0)

        final = self.client.get(f'/api/v1/bookings/{booking_id}/')
        self.assertEqual(float(final.data['amount_due']), 0.0)

        from payments.models import Payment
        deposit_payment = Payment.objects.get(user=self.user, payment_type='manual', amount=1000)
        self.assertEqual(deposit_payment.amount, 1000)

    def test_manual_booking_deposit_rejected_without_guarantee(self):
        rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-05', 1000)
        guest_id = self._guest('manual_deposit_reject@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'payment_type': 'deposit',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_manual_booking_with_rate_plan_and_fixed_markup(self):
        """Наценка фикс. суммой — отрицательное значение = наценка (та же конвенция, что и у процента)."""
        rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-05', 1000)
        guest_id = self._guest('manual_markup@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'price_adjustment_type': 'fixed', 'price_adjustment_value': '-500',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 ночи * 1000 = 4000, минус (-500) = 4500 (наценка)
        self.assertEqual(float(resp.data['total_price']), 4500.0)

    def test_manual_payment_never_charges_platform_commission(self):
        """
        Платформа не касается денег за проживание вообще — даже если у
        владельца активна PlatformCommission (используется только для
        сервисного сбора в виджете), payment_type=manual всегда с
        commission=0.
        """
        from payments.models import PlatformCommission
        commission = PlatformCommission.objects.create(
            name='__test_manual_commission__', commission_percent=10, commission_fixed=0, is_active=True,
        )
        self.user.platform_commission = commission
        self.user.save()

        guest_id = self._guest('manual3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '1000.00', 'payment_type': 'full',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

        from payments.models import Payment
        payment = Payment.objects.filter(user=self.user, payment_type='manual').first()
        self.assertIsNotNone(payment)
        self.assertEqual(payment.amount, 1000)
        self.assertEqual(payment.commission, 0)
        self.assertEqual(payment.amount_after_commission, 1000)

        self.user.refresh_from_db()
        self.assertEqual(self.user.balance, 0)


class BookingResizePartialUpdateTests(APITestCase):
    """
    PATCH /bookings/{id}/ с {check_in, check_out} без переотправки rate_plan
    (resize брони в "шахматке") должен по-прежнему валидировать тарифные
    ограничения (мин. срок, покрытие ценой) — не только пересечение с
    другими бронями, которое не зависит от тарифа.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('resize_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        self.rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-31', 1000, min_nights=3,
        )
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'resize@test.local', 'phone': '+79990000000'
        }, format='json')
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-08-10', 'check_out': '2026-08-13', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)
        self.booking_id = booking_resp.data['id']

    def test_resize_below_min_nights_without_rate_plan_in_payload_is_rejected(self):
        """До фикса rate_plan резолвился в None на partial update — min_nights молча не проверялся."""
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_in': '2026-08-10', 'check_out': '2026-08-11',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_resize_within_min_nights_without_rate_plan_in_payload_succeeds(self):
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_in': '2026-08-15', 'check_out': '2026-08-18',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['check_in'], '2026-08-15')

    def test_resize_outside_price_coverage_without_rate_plan_in_payload_is_rejected(self):
        """Даты вне периода цены тарифа — тоже должно молча не пропускаться при partial update."""
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_in': '2026-09-05', 'check_out': '2026-09-08',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_resize_single_field_check_out_stretching_over_neighbor_is_rejected(self):
        """
        Баг из промпта фронта: перетягивание края брони в шахматке шлёт PATCH
        только с одним полем ({check_out}, без check_in) — до фикса check_in
        резолвился в None, вся проверка доступности (is_available_for_dates и
        всё, что ниже по коду) молча пропускалась, и бронь можно было
        растянуть поверх соседней.
        """
        Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan,
            check_in=date(2026, 8, 20), check_out=date(2026, 8, 23),
            guests_count=1, total_price=3000, source='owner', status='pending',
        )
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_out': '2026-08-21',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_resize_single_field_check_in_stretching_over_neighbor_is_rejected(self):
        """Зеркало — PATCH только с check_in, растягивающий бронь назад поверх соседней."""
        Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan,
            check_in=date(2026, 8, 5), check_out=date(2026, 8, 8),
            guests_count=1, total_price=3000, source='owner', status='pending',
        )
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_in': '2026-08-07',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_move_to_different_unit_with_insufficient_capacity_is_rejected(self):
        """
        Перенос брони целиком на другой юнит (top-drag брони в шахматке) —
        до фикса validate_occupancy запускалась только при создании брони,
        смена unit на update никак вместимость не проверяла.
        """
        tiny_unit = Unit.objects.create(hotel=self.hotel, name='Tiny', adult_capacity=0)
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'unit': tiny_unit.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_move_to_different_unit_that_is_occupied_is_rejected(self):
        other_unit = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        Booking.objects.create(
            unit=other_unit, check_in=date(2026, 8, 10), check_out=date(2026, 8, 13),
            guests_count=1, total_price=1000, source='owner', status='pending', is_manual=True,
        )
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'unit': other_unit.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_move_to_different_unit_succeeds_and_recalculates_price(self):
        """unit теперь в PRICE_RELEVANT_FIELDS — перенос на юнит с другой ценой
        по тому же тарифу должен пересчитать total_price, не оставлять старую."""
        from accounts.testing_utils import add_rate_plan_period
        from rateplans.models import RatePlanUnit
        other_unit = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        RatePlanUnit.objects.create(rate_plan=self.rate_plan, unit=other_unit)
        add_rate_plan_period(self.rate_plan, other_unit, '2026-08-01', '2026-08-31', price=2000)

        before = self.client.get(f'/api/v1/bookings/{self.booking_id}/').data['total_price']

        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'unit': other_unit.id,
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['unit'], other_unit.id)
        self.assertNotEqual(resp.data['total_price'], before)


class EarlyLateCheckinBookingApiTests(APITestCase):
    """Доплата за ранний заезд/поздний выезд при создании обычной брони через API."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('early_late_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+79990000000'
        }, format='json')
        return resp.data['id']

    def test_early_checkin_percent_mode_adds_fee_to_total_price(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent', early_checkin_percent=50,
        )
        guest_id = self._guest('early1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 ночи * 1000 = 4000 + 50% от 1000 (первая ночь) = 4500
        self.assertEqual(float(resp.data['total_price']), 4500.0)
        self.assertEqual(float(resp.data['early_checkin_fee']), 500.0)

    def test_late_checkout_hourly_mode_adds_fee(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1200,
            late_checkout_enabled=True, late_checkout_mode='hourly',
        )
        guest_id = self._guest('late1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_late_checkout': True, 'late_checkout_hours': 4,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 ночи * 1200 = 4800 + (1200/24*4=200) = 5000
        self.assertEqual(float(resp.data['total_price']), 5000.0)
        self.assertEqual(float(resp.data['late_checkout_fee']), 200.0)

    def test_early_checkin_fixed_mode_uses_tariff_amount_automatically(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            early_checkin_enabled=True, early_checkin_mode='fixed', early_checkin_fixed_amount=350,
        )
        guest_id = self._guest('early2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(float(resp.data['total_price']), 4350.0)  # 4000 + 350
        self.assertEqual(float(resp.data['early_checkin_fee']), 350.0)

    def test_early_checkin_fee_field_in_request_is_ignored(self):
        """early_checkin_fee — read-only, всегда считается по правилам тарифа."""
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            early_checkin_enabled=True, early_checkin_mode='fixed', early_checkin_fixed_amount=350,
        )
        guest_id = self._guest('early3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_early_checkin': True, 'early_checkin_fee': '9999.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(float(resp.data['early_checkin_fee']), 350.0)  # не 9999 — поле игнорируется

    def test_requested_early_checkin_without_rate_plan_rejected(self):
        guest_id = self._guest('early4@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_id}], 'is_manual': True,
            'total_price': '1000.00',
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_early_checkin_blocked_when_period_disallows_it(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent',
        )
        from rateplans.models import RatePlanUnit, set_restriction
        rpu = RatePlanUnit.objects.get(rate_plan=rate_plan, unit=self.unit)
        set_restriction(rpu, date(2026, 8, 1), date(2026, 8, 5), early_checkin_allowed=False)

        guest_id = self._guest('early5@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_early_checkin', str(resp.data))

    def test_early_checkin_blocked_when_previous_guest_departs_same_day(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent',
        )
        guest_id = self._guest('early6@test.local')
        # Другая бронь того же юнита выезжает ровно в день заезда новой брони.
        prior = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(prior.status_code, 201, prior.data)

        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-05', 'check_out': '2026-08-08', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_early_checkin', str(resp.data))

    def test_early_checkin_allowed_when_no_departure_conflict(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent',
        )
        guest_id = self._guest('early7@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-05', 'check_out': '2026-08-08', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_late_checkout_blocked_when_period_disallows_it(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000,
            late_checkout_enabled=True, late_checkout_mode='percent',
        )
        from rateplans.models import RatePlanUnit, set_restriction
        rpu = RatePlanUnit.objects.get(rate_plan=rate_plan, unit=self.unit)
        set_restriction(rpu, date(2026, 8, 1), date(2026, 8, 5), late_checkout_allowed=False)

        guest_id = self._guest('late2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_late_checkout': True,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_late_checkout', str(resp.data))

    def test_late_checkout_blocked_when_next_guest_arrives_same_day(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            late_checkout_enabled=True, late_checkout_mode='percent',
        )
        guest_id = self._guest('late3@test.local')
        # Другая бронь того же юнита заезжает ровно в день выезда новой брони.
        later = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-05', 'check_out': '2026-08-08', 'guests_count': 1,
        }, format='json')
        self.assertEqual(later.status_code, 201, later.data)

        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_late_checkout': True,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('requested_late_checkout', str(resp.data))

    def test_late_checkout_allowed_when_no_arrival_conflict(self):
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            late_checkout_enabled=True, late_checkout_mode='percent',
        )
        guest_id = self._guest('late4@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_late_checkout': True,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_new_normal_checkin_blocked_by_neighbors_approved_late_checkout(self):
        """
        Бронь A выезжает 05-го с одобренным requested_late_checkout — номер физически
        занят весь день выезда. Новая бронь B, заезжающая 05-го обычным (не ранним)
        заездом, должна блокироваться is_available_for_dates, а не проходить, как
        было бы при проверке только по check_in/check_out без этих флагов.
        """
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            late_checkout_enabled=True, late_checkout_mode='percent',
        )
        first_guest = self._guest('boundary1@test.local')
        first = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': first_guest}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'requested_late_checkout': True,
        }, format='json')
        self.assertEqual(first.status_code, 201, first.data)

        second_guest = self._guest('boundary2@test.local')
        second = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': second_guest}],
            'check_in': '2026-08-05', 'check_out': '2026-08-08', 'guests_count': 1,
        }, format='json')
        self.assertEqual(second.status_code, 400, second.data)
        self.assertIn('занята', str(second.data))

    def test_new_normal_checkout_blocked_by_neighbors_approved_early_checkin(self):
        """Зеркальный случай: бронь A заехала 05-го с одобренным requested_early_checkin —
        новая бронь B не может выехать 05-го обычным (не поздним) выездом."""
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent',
        )
        first_guest = self._guest('boundary3@test.local')
        first = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': first_guest}],
            'check_in': '2026-08-05', 'check_out': '2026-08-08', 'guests_count': 1,
            'requested_early_checkin': True,
        }, format='json')
        self.assertEqual(first.status_code, 201, first.data)

        second_guest = self._guest('boundary4@test.local')
        second = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': second_guest}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(second.status_code, 400, second.data)
        self.assertIn('занята', str(second.data))


class AdditionalServicesBookingApiTests(APITestCase):
    """Доп. платные услуги при создании брони — увеличивают total_price за каждые сутки."""

    def setUp(self):
        from services.models import Service
        from units.models import UnitService

        self.trial = make_trial_tariff()
        self.user = create_active_user('services_booking_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-04', 1000)

        self.wifi = Service.objects.create(user=self.user, name='Wi-Fi', price=0)
        self.spa = Service.objects.create(user=self.user, name='Спа', price=500)
        UnitService.objects.create(unit=self.unit, service=self.wifi, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.spa, is_available=True)

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+79990000000'
        }, format='json')
        return resp.data['id']

    def test_free_unit_service_auto_included_without_selection(self):
        guest_id = self._guest('svc1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-04', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        service_ids = [bs['service_name'] for bs in resp.data['booking_services']]
        self.assertIn('Wi-Fi', service_ids)
        self.assertEqual(float(resp.data['total_price']), 3000.0)  # доп. услуга не выбрана — цена не растёт

    def test_additional_paid_service_increases_total_price_per_night(self):
        guest_id = self._guest('svc2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-04', 'guests_count': 1,
            'additional_service_ids': [self.spa.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 3 ночи * 1000 = 3000 + 500*3 = 4500
        self.assertEqual(float(resp.data['total_price']), 4500.0)
        spa_entry = next(bs for bs in resp.data['booking_services'] if bs['service_name'] == 'Спа')
        self.assertEqual(spa_entry['quantity'], 3)

    def test_service_not_connected_to_unit_rejected(self):
        from services.models import Service
        foreign_service = Service.objects.create(user=self.user, name='Unrelated', price=100)
        guest_id = self._guest('svc3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-04', 'guests_count': 1,
            'additional_service_ids': [foreign_service.id],
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_service_connected_only_via_unit_category_accepted(self):
        """Услуга подключена не к юниту напрямую, а к его категории (CategoryService) — тоже принимается."""
        from services.models import Service
        from units.models import UnitCategory, CategoryService
        category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit.category = category
        self.unit.save(update_fields=['category'])
        breakfast = Service.objects.create(user=self.user, name='Завтрак', price=300)
        CategoryService.objects.create(category=category, service=breakfast, is_available=True)

        guest_id = self._guest('svc4@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-08-01', 'check_out': '2026-08-04', 'guests_count': 1,
            'additional_service_ids': [breakfast.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(any(bs['service_name'] == 'Завтрак' for bs in resp.data['booking_services']))


class AddRemoveServiceActionTests(APITestCase):
    """POST .../add_service//remove_service после создания брони — тоже должны двигать total_price."""

    def setUp(self):
        from services.models import Service
        from units.models import UnitService

        self.trial = make_trial_tariff()
        self.user = create_active_user('post_create_services_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-04', 1000)
        self.spa = Service.objects.create(user=self.user, name='Спа', price=500)
        UnitService.objects.create(unit=self.unit, service=self.spa, is_available=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'addsvc@test.local', 'phone': '+79990000000'
        }, format='json')
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-08-01', 'check_out': '2026-08-04', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)
        self.booking_id = booking_resp.data['id']
        self.assertEqual(float(booking_resp.data['total_price']), 3000.0)

    def test_add_service_increases_total_price(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking_id}/add_service/', data={
            'service_id': self.spa.id, 'quantity': 3,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

        booking = self.client.get(f'/api/v1/bookings/{self.booking_id}/')
        # 3000 + 500*3 = 4500
        self.assertEqual(float(booking.data['total_price']), 4500.0)

    def test_remove_service_decreases_total_price_back(self):
        self.client.post(f'/api/v1/bookings/{self.booking_id}/add_service/', data={
            'service_id': self.spa.id, 'quantity': 3,
        }, format='json')
        resp = self.client.post(f'/api/v1/bookings/{self.booking_id}/remove_service/', data={
            'service_id': self.spa.id,
        }, format='json')
        self.assertEqual(resp.status_code, 204)

        booking = self.client.get(f'/api/v1/bookings/{self.booking_id}/')
        self.assertEqual(float(booking.data['total_price']), 3000.0)

    def test_add_service_with_price_override_zero_does_not_change_total_price(self):
        """price_override=0 — комплимент гостю, услуга подключена, но денег не добавляет."""
        resp = self.client.post(f'/api/v1/bookings/{self.booking_id}/add_service/', data={
            'service_id': self.spa.id, 'quantity': 3, 'price_override': '0',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

        booking = self.client.get(f'/api/v1/bookings/{self.booking_id}/')
        self.assertEqual(float(booking.data['total_price']), 3000.0)

    def test_remove_service_uses_stored_price_not_current_catalog_price(self):
        """Цена услуги в каталоге изменилась после подключения — списываем ровно то, что было начислено."""
        from services.models import Service

        self.client.post(f'/api/v1/bookings/{self.booking_id}/add_service/', data={
            'service_id': self.spa.id, 'quantity': 3,
        }, format='json')
        self.spa.price = Decimal('999')
        self.spa.save()

        resp = self.client.post(f'/api/v1/bookings/{self.booking_id}/remove_service/', data={
            'service_id': self.spa.id,
        }, format='json')
        self.assertEqual(resp.status_code, 204)

        booking = self.client.get(f'/api/v1/bookings/{self.booking_id}/')
        self.assertEqual(float(booking.data['total_price']), 3000.0)


class AwaitingPaymentEditGuardTests(APITestCase):
    """awaiting_payment — никакие правки брони (PATCH, гости, услуги) недопустимы, только чтение/отмена запрещена отдельно."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('awp_edit_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        # awaiting_payment теперь наступает только у виджет-броней, ждущих
        # оплаты сервисного сбора (см. WidgetBookingCreateSerializer.create) —
        # здесь создаём напрямую через ORM, чтобы проверить сам гейт
        # независимо от способа попадания в этот статус.
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, status='awaiting_payment', total_price=2000,
        )
        guest = Guest.objects.create(created_by=self.owner, first_name='A', last_name='B', email='g@test.local', phone='+79990000000')
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_patch_rejected_while_awaiting_payment(self):
        resp = self.client.patch(f'/api/v1/bookings/{self.booking.id}/', data={'comment': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_add_guest_rejected_while_awaiting_payment(self):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'C', 'last_name': 'D', 'email': 'awp_g2@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/add_guest/', data={
            'guest_id': guest_resp.data['id'],
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_add_service_rejected_while_awaiting_payment(self):
        from services.models import Service
        from units.models import UnitService
        service = Service.objects.create(user=self.owner, name='Spa', price=100)
        UnitService.objects.create(unit=self.unit, service=service, is_available=True)
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/add_service/', data={
            'service_id': service.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400)


class BookingResizeRecalculatesTotalPriceTests(APITestCase):
    """PATCH check_in/check_out (или rate_plan) — total_price должен пересчитываться, если не задан явно."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('resize_recalc_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-31', 1000, min_nights=1,
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'resize_recalc@test.local', 'phone': '+79990000000'
        }, format='json')
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-08-10', 'check_out': '2026-08-13', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)
        self.booking_id = booking_resp.data['id']
        self.assertEqual(float(booking_resp.data['total_price']), 3000.0)  # 3 ночи * 1000

    def test_extending_dates_recalculates_price_automatically(self):
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_out': '2026-08-15',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['total_price']), 5000.0)  # 5 ночей * 1000

    def test_explicit_total_price_in_same_patch_overrides_autocalc(self):
        """Явно переданный total_price — приоритет, автопересчёт не срабатывает (бесплатное продление)."""
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_out': '2026-08-15', 'total_price': '3000.00',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['total_price']), 3000.0)  # продлили бесплатно

    def test_unrelated_field_patch_does_not_touch_total_price(self):
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'comment': 'звонил гость',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['total_price']), 3000.0)

    def test_shrinking_dates_below_paid_amount_surfaces_overpaid_amount(self):
        from payments.models import Payment
        Payment.objects.create(
            user=self.user, booking_id=self.booking_id, amount=Decimal('3000'),
            payment_type='manual', status='paid', customer_email='resize_recalc@test.local',
        )
        resp = self.client.patch(f'/api/v1/bookings/{self.booking_id}/', data={
            'check_out': '2026-08-12',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        # 2 ночи * 1000 = 2000, оплачено 3000 -> переплата 1000
        self.assertEqual(float(resp.data['total_price']), 2000.0)
        self.assertEqual(float(resp.data['amount_due']), 0.0)
        self.assertEqual(float(resp.data['overpaid_amount']), 1000.0)

    def test_manual_booking_without_rate_plan_total_price_untouched_by_resize(self):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'M', 'last_name': 'N', 'email': 'resize_manual@test.local', 'phone': '+79990000000'
        }, format='json')
        manual_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guests': [{'guest_id': guest_resp.data['id']}], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '12345.00',
        }, format='json')
        self.assertEqual(manual_resp.status_code, 201, manual_resp.data)
        manual_id = manual_resp.data['id']

        resp = self.client.patch(f'/api/v1/bookings/{manual_id}/', data={
            'check_out': '2026-08-08',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['total_price']), 12345.0)  # без rate_plan — пересчитывать нечего


class BookingStateMachineTests(APITestCase):
    """confirm/cancel — переходы разрешены только из ожидаемых статусов."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('state_machine_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=1, is_manual=True, total_price=1000, status='pending',
        )

    def test_confirm_from_pending_succeeds(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/confirm/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'confirmed')

    def test_confirm_from_confirmed_rejected(self):
        self.booking.status = 'confirmed'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/confirm/')
        self.assertEqual(resp.status_code, 400)

    def test_confirm_from_canceled_rejected(self):
        self.booking.status = 'canceled'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/confirm/')
        self.assertEqual(resp.status_code, 400)

    def test_cancel_from_pending_succeeds(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'canceled')

    def test_cancel_with_comment_stores_it(self):
        resp = self.client.post(
            f'/api/v1/bookings/{self.booking.id}/cancel/', data={'comment': 'Бронь была создана по ошибке'},
            format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'canceled')
        self.assertEqual(self.booking.cancellation_comment, 'Бронь была создана по ошибке')
        self.assertEqual(
            self.client.get(f'/api/v1/bookings/{self.booking.id}/').data['cancellation_comment'],
            'Бронь была создана по ошибке',
        )

    def test_cancel_without_comment_leaves_it_blank(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.booking.refresh_from_db()
        self.assertFalse(self.booking.cancellation_comment)

    def test_cancel_by_expiration_does_not_set_owner_comment(self):
        """Автоматическая отмена (expire_unpaid_bookings) не передаёт comment — поле остаётся пустым."""
        from .services import cancel_booking
        cancel_booking(self.booking, reason='expired')
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.cancellation_reason, 'expired')
        self.assertFalse(self.booking.cancellation_comment)

    def test_cancel_already_canceled_rejected(self):
        self.booking.status = 'canceled'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 400)

    def test_cancel_completed_rejected(self):
        self.booking.status = 'completed'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 400)

    def test_confirm_from_awaiting_payment_rejected(self):
        """awaiting_payment — только система (вебхук/таймаут) может сдвинуть статус, не владелец вручную."""
        self.booking.status = 'awaiting_payment'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/confirm/')
        self.assertEqual(resp.status_code, 400)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'awaiting_payment')

    def test_cancel_from_awaiting_payment_rejected(self):
        """awaiting_payment — владелец не может отменить вручную (гонка с ответом провайдера)."""
        self.booking.status = 'awaiting_payment'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 400)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'awaiting_payment')

    def test_direct_status_patch_is_ignored(self):
        """
        Баг из аудита безопасности: PATCH {"status": ...} менял статус
        напрямую, в обход confirm()/cancel_booking() (расчёт возврата,
        owner_settlement_amount_at_cancellation, уведомления). Теперь
        status в теле PATCH молча игнорируется — как и остальные
        защищённые поля (payment_type/guests/additional_service_ids) —
        менять статус можно только через confirm/cancel/check_in/check_out.
        """
        resp = self.client.patch(
            f'/api/v1/bookings/{self.booking.id}/', data={'status': 'canceled'}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'pending')
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'pending')


class BookingAwaitingPaymentStatusTests(APITestCase):
    """
    Бронь, создаваемая владельцем/менеджером (не через виджет), никогда не
    попадает в awaiting_payment — этот статус теперь только для
    виджет-броней, ждущих оплаты сервисного сбора платформы (см.
    WidgetBookingCreateSerializer.create(), widget/tests.py). guarantee_type
    тарифа здесь ни на что не влияет — он остаётся только предустановкой
    суммы для payment_type='deposit' при ручной фиксации оплаты владельцем
    (см. ManualBookingTests.test_manual_booking_with_deposit_payment_type_charges_guarantee_amount).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('awaiting_payment_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_prepayment_rate_plan_booking_still_starts_as_pending(self):
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-05', 1000,
            guarantee_type='prepayment', guarantee_prepayment_type='percent',
            guarantee_prepayment_percent_base='total', guarantee_prepayment_percent=40,
        )
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'awp@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['status'], 'pending')

    def test_no_guarantee_rate_plan_booking_starts_as_pending(self):
        """guarantee_type=none (дефолт) — тем более не влияет, бронь как обычно pending."""
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'awp_none@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['status'], 'pending')

    def test_manual_booking_still_starts_as_pending(self):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'awp2@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'is_manual': True, 'total_price': '1000',
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['status'], 'pending')

    def test_service_fee_payment_moves_awaiting_payment_to_pending_and_counts_as_paid(self):
        """
        Сервисный сбор — не оплата проживания: успешный платёж снимает
        awaiting_payment, но НЕ подтверждает бронь (в confirmed переводит
        только владелец вручную). total_price не меняется (сбор — часть
        рэковой цены, не вычитается из неё); paid_amount — строго про manual
        (тут его нет), оплаченный сбор виден отдельно в
        get_service_fee_paid_amount(), amount_due считает обе части вместе.
        """
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, total_price=1000, status='awaiting_payment',
        )
        provider = PaymentProvider.objects.create(name='Test', slug='test-awp', is_active=True)
        payment = Payment.objects.create(
            user=self.owner, booking=booking, amount=100, payment_type='service_fee',
            provider=provider, customer_email='guest@test.local',
        )
        payment.mark_as_paid()

        booking.refresh_from_db()
        self.assertEqual(booking.status, 'pending')
        self.assertEqual(booking.total_price, Decimal('1000'))  # рэковая цена, сбор не вычитается
        self.assertEqual(booking.get_paid_amount(), Decimal('0'))  # paid_amount — только manual
        self.assertEqual(booking.get_service_fee_paid_amount(), Decimal('100'))
        self.assertEqual(booking.get_amount_due(), Decimal('900'))  # 1000 - (0 + 100)

    def test_record_manual_payment_rejected_while_awaiting_payment(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, total_price=1000, status='awaiting_payment',
        )

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_payment/')
        self.assertEqual(resp.status_code, 400)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'awaiting_payment')
        self.assertEqual(booking.get_paid_amount(), Decimal('0'))


class BookingGuaranteeNoticeSnapshotTests(APITestCase):
    """
    guarantee_notice — чисто информационное поле для владельца, но должно
    отражать настройки тарифа НА МОМЕНТ СОЗДАНИЯ брони, а не текущие: если
    тариф впоследствии включат/выключат гарантию, у уже существующих броней
    это поле не должно меняться задним числом (см. Booking.guarantee_required/
    guarantee_amount, bookings.utils.get_booking_guarantee_notice).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guarantee_snapshot_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_no_guarantee_at_creation_stays_none_after_rate_plan_gets_guarantee_enabled(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1,
        )
        self.assertIsNone(self.client.get(f'/api/v1/bookings/{booking.id}/').data['guarantee_notice'])

        rate_plan.guarantee_type = 'prepayment'
        rate_plan.guarantee_prepayment_type = 'percent'
        rate_plan.guarantee_prepayment_percent_base = 'total'
        rate_plan.guarantee_prepayment_percent = 40
        rate_plan.save()

        resp = self.client.get(f'/api/v1/bookings/{booking.id}/')
        self.assertIsNone(resp.data['guarantee_notice'])

    def test_guarantee_required_at_creation_stays_after_rate_plan_removes_guarantee(self):
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-05', 1000,
            guarantee_type='prepayment', guarantee_prepayment_type='percent',
            guarantee_prepayment_percent_base='total', guarantee_prepayment_percent=40,
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, total_price=Decimal('1000'),
        )
        resp = self.client.get(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(resp.data['guarantee_notice'], {'required': True, 'amount': '400.00'})

        rate_plan.guarantee_type = 'none'
        rate_plan.save()

        resp = self.client.get(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(resp.data['guarantee_notice'], {'required': True, 'amount': '400.00'})

    def test_booking_created_after_rate_plan_change_reflects_new_setting(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        rate_plan.guarantee_type = 'prepayment'
        rate_plan.guarantee_prepayment_type = 'fixed'
        rate_plan.guarantee_prepayment_fixed_amount = Decimal('150')
        rate_plan.save()

        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1,
        )
        resp = self.client.get(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(resp.data['guarantee_notice'], {'required': True, 'amount': '150.00'})


@patch('core.constants.SERVICE_FEE_AUTO_REFUND_ENABLED', True)
class BookingCancellationRefundTests(APITestCase):
    """
    Отмена брони: разделение денег «через сервис» / «напрямую владельцу».
    Сервисный сбор возвращается гостю ВСЕГДА целиком (штраф за отмену тарифа
    и комиссия эквайринга сейчас на это никак не влияют — см.
    bookings.services.get_cancellation_preview/Payment.process_refund) —
    штраф касается только денег, уже полученных владельцем напрямую
    (manual_paid), и остаётся чисто информационной подсказкой для владельца.
    Отсутствие автовозврата для ручных броней — тоже проверяется здесь.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('cancel_refund_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        PaymentProvider.objects.get_or_create(
            slug='__test_cancel_refund_provider__',
            defaults=dict(name='Cancel Refund Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('2'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
        )
        self.provider = PaymentProvider.objects.get(slug='__test_cancel_refund_provider__')
        PaymentProvider.objects.get_or_create(
            slug='__test_cancel_refund_provider_free__',
            defaults=dict(name='Cancel Refund Provider (no fee)', config={}, is_active=False, is_default=False,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
        )
        self.free_provider = PaymentProvider.objects.get(slug='__test_cancel_refund_provider_free__')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _non_manual_booking(self, penalty_type='fixed', penalty_amount=0, price=Decimal('3750'), check_in=None):
        # Заезд по умолчанию далеко в будущем (> SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN
        # дней) — эти тесты проверяют математику возврата/штрафа, а не окно
        # автовозврата (для него — отдельный тест-класс ниже).
        check_in = check_in or (date.today() + timedelta(days=30))
        check_out = check_in + timedelta(days=4)
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, check_in, check_out, price,
            cancellation_penalty_type=penalty_type, cancellation_penalty_amount=penalty_amount,
        )
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='g@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in, check_out=check_out,
            guests_count=1, is_manual=False, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        return booking

    def _payment(self, booking, amount, payment_type, provider=None, paid_at=None):
        return Payment.objects.create(
            user=self.user, booking=booking, provider=provider,
            amount=Decimal(amount), payment_type=payment_type, status='paid',
            customer_email='g@test.local', paid_at=paid_at or timezone.now(),
        )

    def test_manual_booking_cancel_never_auto_refunds(self):
        booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=1, is_manual=True, total_price=Decimal('15000'), status='confirmed',
        )
        manual_payment = self._payment(booking, '15000', 'manual', provider=None)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_via_platform']), 0.0)
        self.assertEqual(float(resp.data['owner_settlement_amount']), 15000.0)
        self.assertEqual(resp.data['refunded_payment_ids'], [])

        manual_payment.refresh_from_db()
        self.assertEqual(manual_payment.status, 'paid')  # не тронут — это не наша транзакция

    def test_single_platform_payment_refunded_in_full(self):
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=0)
        # paid_at в прошлом — иначе не пройдёт SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT
        # (свежий платёж не возвращается мгновенно, см. ServiceFeeRefundWindowTests).
        payment = self._payment(
            booking, '5000', 'service_fee', provider=self.provider, paid_at=timezone.now() - timedelta(days=2),
        )

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['acquiring_fee_amount']), 0.0)  # временно отключено
        self.assertEqual(float(resp.data['refund_via_platform']), 5000.0)
        self.assertEqual(float(resp.data['owner_settlement_amount']), 0.0)
        self.assertEqual(resp.data['refunded_payment_ids'], [payment.id])

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(payment.refund_penalty_amount, 0)
        self.assertEqual(payment.refund_provider_fee_amount, 0)
        self.assertEqual(payment.refund_amount, 5000)

    def test_two_service_fee_payments_both_refunded_in_full(self):
        """Два платежа через сервис по одной брони — оба возвращаются целиком, штраф по тарифу
        (без manual-денег) их не касается вовсе."""
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=3000, price=Decimal('3750'))
        # Оба платежа в прошлом — иначе не пройдёт SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT
        # (считается от самого позднего из них).
        deposit = self._payment(
            booking, '5000', 'service_fee', provider=self.free_provider,
            paid_at=timezone.now() - timedelta(days=3),
        )
        topup = self._payment(
            booking, '10000', 'service_fee', provider=self.free_provider,
            paid_at=timezone.now() - timedelta(days=2),
        )

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        # manual_paid=0 → penalty_amount капается в 0, штраф тарифа (3000) сервисного сбора не касается.
        self.assertEqual(float(resp.data['penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_via_platform']), 15000.0)

        deposit.refresh_from_db()
        topup.refresh_from_db()
        self.assertEqual(deposit.status, 'refunded')
        self.assertEqual(topup.status, 'refunded')
        self.assertEqual(deposit.refund_amount, 5000)
        self.assertEqual(topup.refund_amount, 10000)

    def test_service_fee_plus_manual_cash_owner_settlement(self):
        """Сервисный сбор 5000 через эквайринг + 10000 наличными за проживание — при отмене без штрафа
        гость должен получить назад 5000 через эквайринг целиком, а 10000 наличными владелец возвращает сам."""
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=0)
        deposit = self._payment(booking, '5000', 'service_fee', provider=self.provider)
        cash = self._payment(booking, '10000', 'manual', provider=None)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['acquiring_fee_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_via_platform']), 5000.0)
        self.assertEqual(float(resp.data['owner_settlement_amount']), 10000.0)

        cash.refresh_from_db()
        self.assertEqual(cash.status, 'paid')  # наличные — не наша транзакция, не трогаем

    def test_penalty_larger_than_manual_does_not_touch_platform_amount(self):
        """Штраф по тарифу больше, чем manual_paid, — раньше остаток «съедал» сервисный сбор,
        теперь штраф капается по manual_paid и сервисного сбора вообще не касается."""
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=5000)
        deposit = self._payment(booking, '5000', 'service_fee', provider=self.free_provider)
        cash = self._payment(booking, '3000', 'manual', provider=None)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['penalty_amount']), 3000.0)  # капается по manual_paid=3000, не по 5000
        self.assertEqual(float(resp.data['owner_settlement_amount']), 0.0)  # штраф съел все наличные
        self.assertEqual(float(resp.data['refund_via_platform']), 5000.0)  # сервисный сбор не тронут

    def test_cancellation_preview_does_not_mutate_state(self):
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=0)
        payment = self._payment(booking, '5000', 'service_fee', provider=self.provider)

        resp = self.client.get(f'/api/v1/bookings/{booking.id}/cancellation_preview/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_via_platform']), 5000.0)
        self.assertNotIn('penalty_on_platform', resp.data)

        booking.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(booking.status, 'confirmed')
        self.assertEqual(payment.status, 'paid')

        # cancellation_preview — не отмена, снэпшот на отмену не проставляется.
        self.assertIsNone(booking.owner_settlement_amount_at_cancellation)

    def test_owner_settlement_amount_snapshotted_at_cancellation(self):
        """owner_settlement_amount_at_cancellation фиксируется РОВНО на момент отмены и не
        пересчитывается позже — в отличие от cancellation_preview, который живой."""
        booking = self._non_manual_booking(penalty_type='fixed', penalty_amount=300)
        self._payment(booking, '1000', 'manual', provider=None)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['owner_settlement_amount']), 700.0)

        booking.refresh_from_db()
        self.assertEqual(booking.owner_settlement_amount_at_cancellation, Decimal('700'))

        # Отдаётся и через обычный GET брони (а не только в разовом ответе cancel/).
        get_resp = self.client.get(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(float(get_resp.data['owner_settlement_amount_at_cancellation']), 700.0)


@patch('core.constants.SERVICE_FEE_AUTO_REFUND_ENABLED', True)
class ServiceFeeRefundWindowTests(APITestCase):
    """
    Автовозврат сервисного сбора при отмене (при SERVICE_FEE_AUTO_REFUND_ENABLED=True,
    см. отдельно ServiceFeeAutoRefundDisabledTests для случая, когда он выключен
    целиком — как сейчас настроено по умолчанию):
    - если с оплаты сбора прошло МЕНЬШЕ SERVICE_FEE_AUTO_REFUND_MIN_DAYS_SINCE_PAYMENT
      суток ("период на подумать") — возврат сразу, независимо от дистанции
      до заезда;
    - иначе — возврат только если до заезда больше
      SERVICE_FEE_AUTO_REFUND_DAYS_BEFORE_CHECKIN дней; ближе — не
      запускается, письмо уходит в поддержку.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('refund_window_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_refund_window_provider__',
            defaults=dict(name='Refund Window Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _booking_with_service_fee(self, check_in, paid_at=None):
        # paid_at по умолчанию — в прошлом (не «только что»), чтобы тесты
        # окна по check_in не зависели от второго, независимого условия
        # (см. test_paid_too_recently_... — там наоборот, заезд далеко, а
        # платёж свежий).
        check_out = check_in + timedelta(days=4)
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, check_in, check_out, Decimal('3750'),
            cancellation_penalty_type='fixed', cancellation_penalty_amount=0,
        )
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='g@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in, check_out=check_out,
            guests_count=1, is_manual=False, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        Payment.objects.create(
            user=self.user, booking=booking, provider=self.provider, amount=Decimal('5000'),
            payment_type='service_fee', status='paid', customer_email='g@test.local',
            paid_at=paid_at or (timezone.now() - timedelta(days=2)),
        )
        return booking

    def test_far_from_checkin_refunds_automatically(self):
        booking = self._booking_with_service_fee(date.today() + timedelta(days=30))
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data['service_fee_refund_auto'])
        self.assertEqual(len(resp.data['refunded_payment_ids']), 1)

        payment = Payment.objects.get(booking=booking, payment_type='service_fee')
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(len(mail.outbox), 1)  # только письмо гостю про отмену, поддержка не при чём

    def test_close_to_checkin_skips_auto_refund_without_notifying_support(self):
        """Автовозврат не запускается — но письмо в поддержку больше не шлём (слишком частый
        случай), владелец сам инициирует возврат через POST /payments/{id}/refund/."""
        booking = self._booking_with_service_fee(date.today() + timedelta(days=5))
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(resp.data['service_fee_refund_auto'])
        self.assertEqual(resp.data['refunded_payment_ids'], [])

        payment = Payment.objects.get(booking=booking, payment_type='service_fee')
        self.assertEqual(payment.status, 'paid')  # не тронут — обрабатывается вручную

        self.assertEqual(len(mail.outbox), 1)  # только письмо гостю про отмену

    def test_paid_very_recently_refunds_immediately_even_close_to_checkin(self):
        """Заезд близко (<14 дней), но сбор оплачен только что — "период на подумать" пропускает проверку заезда."""
        booking = self._booking_with_service_fee(date.today() + timedelta(days=5), paid_at=timezone.now())
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data['service_fee_refund_auto'])
        self.assertEqual(len(resp.data['refunded_payment_ids']), 1)

        payment = Payment.objects.get(booking=booking, payment_type='service_fee')
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(len(mail.outbox), 1)  # только письмо гостю про отмену, поддержка не при чём


class ServiceFeeAutoRefundDisabledTests(APITestCase):
    """SERVICE_FEE_AUTO_REFUND_ENABLED=False (текущее значение по умолчанию) —
    автовозврат сервисного сбора не запускается никогда при отмене, даже если
    выполнены оба условия, которые при включённом флаге дали бы автовозврат
    (заезд далеко + платёж только что оплачен), см. ServiceFeeRefundWindowTests."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('refund_disabled_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_refund_disabled_provider__',
            defaults=dict(name='Refund Disabled Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_far_from_checkin_and_fresh_payment_still_no_auto_refund(self):
        check_in = date.today() + timedelta(days=30)
        check_out = check_in + timedelta(days=4)
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, check_in, check_out, Decimal('3750'),
            cancellation_penalty_type='fixed', cancellation_penalty_amount=0,
        )
        guest = Guest.objects.create(
            created_by=self.user, first_name='A', last_name='B', email='g@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in, check_out=check_out,
            guests_count=1, is_manual=False, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        payment = Payment.objects.create(
            user=self.user, booking=booking, provider=self.provider, amount=Decimal('5000'),
            payment_type='service_fee', status='paid', customer_email='g@test.local',
            paid_at=timezone.now(),
        )

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(resp.data['service_fee_refund_auto'])
        self.assertEqual(resp.data['refunded_payment_ids'], [])

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')  # не тронут — владелец инициирует возврат сам


class ChannelBookingRestrictionsTests(APITestCase):
    """
    source=channel — статус и содержимое определяются каналом продаж, не
    владельцем: правки полностью заблокированы (см.
    bookings.services.assert_booking_editable), а "отмена" от обычного
    владельца — это только запрос на почту поддержки, не реальная отмена
    (см. request_channel_booking_cancellation). Суперпользователь отменяет
    напрямую, без email-запроса (после того как сам обработал возврат в
    канале — за пределами этого теста).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('channel_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        # Как sales_channels.webhooks::channel_webhook создаёт входящие брони —
        # напрямую status=confirmed, без rate_plan.
        from sales_channels.models import SalesChannel, ChannelConnection
        channel = SalesChannel.objects.create(
            name='__test_yandex_travel__', slug='__test_yandex_travel__', is_active=True,
        )
        connection = ChannelConnection.objects.create(user=self.owner, channel=channel)
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 9, 1), check_out=date(2026, 9, 5),
            guests_count=1, source='channel', is_manual=True, status='confirmed',
            total_price=Decimal('10000'), channel_connection=connection,
        )
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='g@test.local', phone='+79990000000'
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_channel_name_exposed_in_api(self):
        resp = self.client.get(f'/api/v1/bookings/{self.booking.id}/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['channel_name'], '__test_yandex_travel__')
        self.assertEqual(resp.data['channel_connection'], self.booking.channel_connection_id)

    def test_patch_rejected_for_channel_booking(self):
        resp = self.client.patch(f'/api/v1/bookings/{self.booking.id}/', data={'comment': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_add_guest_rejected_for_channel_booking(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/add_guest/', data={
            'child_age': 5,
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_confirm_rejected_for_channel_booking(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/confirm/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_record_manual_payment_rejected_for_channel_booking(self):
        """Деньги по channel-брони идут через канал продаж, а не напрямую владельцу — фиксировать оплату здесь нельзя."""
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/record_manual_payment/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_record_manual_refund_rejected_for_channel_booking(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/record_manual_refund/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_editing_still_blocked_after_completed(self):
        """
        Блокировка редактирования channel-брони не завязана на статус —
        держится и после complete_past_bookings/check_out (status=completed),
        не только для confirmed/pending.
        """
        self.booking.status = 'completed'
        self.booking.save(update_fields=['status'])

        resp = self.client.patch(f'/api/v1/bookings/{self.booking.id}/', data={'comment': 'x'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

        resp2 = self.client.post(f'/api/v1/bookings/{self.booking.id}/record_manual_payment/')
        self.assertEqual(resp2.status_code, 400, resp2.data)

    def test_cancellation_request_rejected_once_completed(self):
        """Заезд/выезд по channel-брони уже состоялся — запрос на отмену больше не имеет смысла."""
        self.booking.status = 'completed'
        self.booking.save(update_fields=['status'])
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_cancel_only_requests_via_email_and_is_idempotent(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'cancellation_requested')
        self.assertFalse(resp.data['already_requested'])
        self.assertIsNotNone(resp.data['cancellation_requested_at'])

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'confirmed')  # бронь НЕ отменена
        self.assertIsNotNone(self.booking.cancellation_requested_at)
        self.assertEqual(len(mail.outbox), 1)  # письмо в поддержку

        # Повторный запрос — идемпотентно, письмо повторно не шлётся
        resp2 = self.client.post(f'/api/v1/bookings/{self.booking.id}/cancel/')
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertTrue(resp2.data['already_requested'])
        self.assertEqual(len(mail.outbox), 1)

    def test_superuser_cancel_actually_cancels_without_support_email(self):
        admin = create_active_user('channel_admin', tariff=self.trial, is_superuser=True, is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(admin))
        resp = self.client.post(
            f'/api/v1/bookings/{self.booking.id}/cancel/', HTTP_X_ACT_AS_USER=str(self.owner.id),
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'canceled')

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'canceled')
        # 1 письмо — гостю об отмене; поддержке НЕ пишем (нет service_fee платежей и это не email-запрос)
        self.assertEqual(len(mail.outbox), 1)


class RecordManualRefundTests(APITestCase):
    """
    POST /bookings/{id}/record_manual_refund/ — пометка о возврате гостю
    денег, полученных владельцем напрямую (payment_type=manual). Чисто
    бухгалтерская запись, реальных денег не двигает.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('manual_refund_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def _booking_with_manual_payment(self, penalty_amount=0, price=Decimal('1000')):
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, date(2026, 8, 1), date(2026, 8, 5), price,
            cancellation_penalty_type='fixed', cancellation_penalty_amount=penalty_amount,
        )
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='g@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=1, is_manual=False, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        Payment.objects.create(
            user=self.owner, booking=booking, amount=price, payment_type='manual',
            status='paid', customer_email='g@test.local',
        )
        return booking

    def test_default_amount_matches_cancellation_preview(self):
        """Штраф 300 из 1000 оплаченных напрямую — по умолчанию возврат 700, как и в превью отмены."""
        booking = self._booking_with_manual_payment(penalty_amount=300)
        preview = self.client.get(f'/api/v1/bookings/{booking.id}/cancellation_preview/')
        self.assertEqual(float(preview.data['owner_settlement_amount']), 700.0)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refunded_amount']), 700.0)
        self.assertEqual(float(resp.data['paid_amount']), 300.0)  # 1000 - 700 возвращённых

    def test_explicit_zero_keeps_full_amount_as_penalty_compensation(self):
        booking = self._booking_with_manual_payment(penalty_amount=300)
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '0'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refunded_amount']), 0.0)
        self.assertEqual(float(resp.data['paid_amount']), 1000.0)

    def test_explicit_full_amount_waives_penalty(self):
        booking = self._booking_with_manual_payment(penalty_amount=300)
        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '1000'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refunded_amount']), 1000.0)
        self.assertEqual(float(resp.data['paid_amount']), 0.0)

    def test_custom_amount_between(self):
        booking = self._booking_with_manual_payment(penalty_amount=300)
        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '450'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refunded_amount']), 450.0)
        self.assertEqual(float(resp.data['paid_amount']), 550.0)

    def test_partial_refund_keeps_payment_status_paid(self):
        """Частичный возврат (450 из 1000) — деньги ещё частично у владельца, статус платежа
        остаётся 'paid', refunded_at всё равно проставляется."""
        booking = self._booking_with_manual_payment(penalty_amount=0)
        self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '450'}, format='json'
        )
        payment = booking.payments.get(payment_type='manual')
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.refunded_amount, Decimal('450'))
        self.assertIsNotNone(payment.refunded_at)

    def test_full_refund_flips_payment_status_to_refunded(self):
        """Возврат на всю сумму платежа — статус переключается на 'refunded' (единообразие
        с возвратом через POST /payments/{id}/refund/, см. Payment.process_refund)."""
        booking = self._booking_with_manual_payment(penalty_amount=0)
        self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '1000'}, format='json'
        )
        payment = booking.payments.get(payment_type='manual')
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(payment.refunded_amount, Decimal('1000'))
        self.assertIsNotNone(payment.refunded_at)

    def test_amount_exceeding_manual_paid_rejected(self):
        booking = self._booking_with_manual_payment(penalty_amount=0)
        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '1500'}, format='json'
        )
        self.assertEqual(resp.status_code, 400)

    def test_no_manual_payment_rejected(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-03', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_refund/')
        self.assertEqual(resp.status_code, 400)

    def test_service_fee_never_affected_by_manual_refund(self):
        """Возврат manual-денег никак не должен трогать сервисный сбор (у нас его тут вообще нет)."""
        booking = self._booking_with_manual_payment(penalty_amount=300)
        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_manual_refund_fee_provider__',
            defaults=dict(name='Manual Refund Fee Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        fee_payment = Payment.objects.create(
            user=self.owner, booking=booking, provider=provider, amount=Decimal('150'),
            payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_refund/')
        fee_payment.refresh_from_db()
        self.assertEqual(fee_payment.status, 'paid')
        self.assertEqual(fee_payment.refunded_amount, Decimal('0'))

    def test_repeated_calls_are_capped_by_remaining_manual_paid(self):
        """Повторный вызов после уже частичного возврата не может превысить оставшееся."""
        booking = self._booking_with_manual_payment(penalty_amount=0)
        first = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '600'}, format='json'
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(float(first.data['paid_amount']), 400.0)

        too_much = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '500'}, format='json'
        )
        self.assertEqual(too_much.status_code, 400)

        rest = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '400'}, format='json'
        )
        self.assertEqual(rest.status_code, 200, rest.data)
        self.assertEqual(float(rest.data['manual_refunded_amount']), 1000.0)
        self.assertEqual(float(rest.data['paid_amount']), 0.0)

    def test_at_cancellation_flag_snapshots_amount(self):
        booking = self._booking_with_manual_payment(penalty_amount=300)
        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/',
            data={'amount': '700', 'at_cancellation': True}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refund_amount_at_cancellation']), 700.0)

        booking.refresh_from_db()
        self.assertEqual(booking.manual_refund_amount_at_cancellation, Decimal('700'))

    def test_without_at_cancellation_flag_snapshot_not_touched(self):
        """Возврат через отдельную кнопку на странице брони (без флага) — снэпшот аннуляции
        не заполняется, даже когда общая агрегация manual_refunded_amount меняется."""
        booking = self._booking_with_manual_payment(penalty_amount=0)
        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '400'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['manual_refunded_amount']), 400.0)
        self.assertIsNone(resp.data['manual_refund_amount_at_cancellation'])

        booking.refresh_from_db()
        self.assertIsNone(booking.manual_refund_amount_at_cancellation)

    def test_later_plain_refund_does_not_overwrite_cancellation_snapshot(self):
        """Снэпшот аннуляции зафиксирован — последующий обычный возврат (без флага, например
        через кнопку на странице брони) не должен его перезаписывать/затирать."""
        booking = self._booking_with_manual_payment(penalty_amount=0)
        first = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/',
            data={'amount': '600', 'at_cancellation': True}, format='json'
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(float(first.data['manual_refund_amount_at_cancellation']), 600.0)

        second = self.client.post(
            f'/api/v1/bookings/{booking.id}/record_manual_refund/', data={'amount': '400'}, format='json'
        )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(float(second.data['manual_refunded_amount']), 1000.0)
        self.assertEqual(float(second.data['manual_refund_amount_at_cancellation']), 600.0)  # не тронут


class BookingTotalPriceEditGuardTests(APITestCase):
    """
    total_price не может быть установлен владельцем ниже уже оплаченного
    сервисного сбора — эти деньги реально прошли через платформу, а не
    вычитаются из total_price (см. Booking.get_paid_amount).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('price_guard_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, is_manual=True, total_price=Decimal('1000'), status='confirmed',
        )
        provider = PaymentProvider.objects.create(name='Test', slug='__test_price_guard_provider__', is_active=True)
        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=Decimal('300'), payment_type='service_fee',
            status='paid', provider=provider, customer_email='guest@test.local',
        )

    def test_total_price_below_service_fee_paid_rejected(self):
        resp = self.client.patch(
            f'/api/v1/bookings/{self.booking.id}/', data={'total_price': '200'}, format='json'
        )
        self.assertEqual(resp.status_code, 400)

    def test_total_price_equal_to_service_fee_paid_accepted(self):
        resp = self.client.patch(
            f'/api/v1/bookings/{self.booking.id}/', data={'total_price': '300'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_total_price_above_service_fee_paid_accepted(self):
        resp = self.client.patch(
            f'/api/v1/bookings/{self.booking.id}/', data={'total_price': '5000'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)


class BookingCheckInCheckOutTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('checkinout_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        # check_out — в прошлом: тесты на успешное завершение брони не должны
        # спотыкаться о проверку "нельзя выселить раньше даты выезда" ниже.
        today = date.today()
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=today - timedelta(days=6), check_out=today - timedelta(days=2),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )

    def test_check_in_requires_confirmed_status(self):
        self.booking.status = 'pending'
        self.booking.save()
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 400)

    def test_check_in_then_check_out_completes_booking(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['actual_check_in_at'])

        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['actual_check_out_at'])
        self.assertEqual(resp.data['status'], 'completed')

    def test_check_in_before_checkin_date_rejected(self):
        """Дата заезда ещё не наступила — заселить нельзя."""
        self.booking.check_in = date.today() + timedelta(days=3)
        self.booking.check_out = date.today() + timedelta(days=7)
        self.booking.save(update_fields=['check_in', 'check_out'])

        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 400, resp.data)

        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.actual_check_in_at)

    def test_check_in_on_checkin_date_itself_allowed(self):
        """Проверка по дате, не по времени — заселить можно уже в саму дату заезда."""
        self.booking.check_in = date.today()
        self.booking.check_out = date.today() + timedelta(days=4)
        self.booking.save(update_fields=['check_in', 'check_out'])

        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['actual_check_in_at'])

    def test_double_check_in_rejected(self):
        self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 400)

    def test_check_out_requires_check_in_first(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')
        self.assertEqual(resp.status_code, 400)

    def test_check_out_before_checkout_date_rejected(self):
        """Дата выезда ещё не наступила — выселить нельзя, даже если гость уже заселён."""
        self.booking.check_out = date.today() + timedelta(days=3)
        self.booking.save(update_fields=['check_out'])

        self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')
        self.assertEqual(resp.status_code, 400, resp.data)

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'confirmed')
        self.assertIsNone(self.booking.actual_check_out_at)

    def test_check_out_on_checkout_date_itself_allowed(self):
        """Проверка по дате, не по времени — выселить можно уже в саму дату выезда, а не только после неё."""
        self.booking.check_out = date.today()
        self.booking.save(update_fields=['check_out'])

        self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'completed')

    def test_undo_check_in_reverts_to_not_checked_in(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertIsNotNone(resp.data['actual_check_in_at'])

        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/undo_check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNone(resp.data['actual_check_in_at'])

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'confirmed')

        # После отката можно заселить заново
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['actual_check_in_at'])

    def test_undo_check_in_requires_checked_in(self):
        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/undo_check_in/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_undo_check_in_rejected_after_check_out(self):
        self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')

        resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/undo_check_in/')
        self.assertEqual(resp.status_code, 400, resp.data)

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'completed')
        self.assertIsNotNone(self.booking.actual_check_in_at)


class CompletedBookingOwnerLockTests(APITestCase):
    """
    Завершённую бронь владелец/менеджер не может редактировать (кроме
    комментария) или удалить — только суперпользователь. См.
    bookings.services.assert_booking_not_completed_for_owner.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('completed_lock_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def _make_completed_booking(self, **extra):
        today = date.today()
        defaults = dict(
            unit=self.unit, check_in=today - timedelta(days=6), check_out=today - timedelta(days=2),
            guests_count=1, is_manual=True, total_price=Decimal('1000'), status='completed', source='owner',
        )
        defaults.update(extra)
        return Booking.objects.create(**defaults)

    def test_owner_cannot_edit_completed_booking(self):
        booking = self._make_completed_booking()
        resp = self.client.patch(f'/api/v1/bookings/{booking.id}/', data={'total_price': '5000.00'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_can_edit_comment_on_completed_booking(self):
        booking = self._make_completed_booking()
        resp = self.client.patch(f'/api/v1/bookings/{booking.id}/', data={'comment': 'заметка'}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        booking.refresh_from_db()
        self.assertEqual(booking.comment, 'заметка')

    def test_owner_cannot_mix_comment_with_other_fields_on_completed_booking(self):
        booking = self._make_completed_booking()
        resp = self.client.patch(f'/api/v1/bookings/{booking.id}/', data={
            'comment': 'заметка', 'total_price': '5000.00',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_cannot_add_service_to_completed_booking(self):
        from services.models import Service

        booking = self._make_completed_booking()
        service = Service.objects.create(user=self.owner, name='S', price=Decimal('10'))
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/add_service/', data={
            'service_id': service.id,
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_cannot_delete_completed_booking(self):
        booking = self._make_completed_booking()
        resp = self.client.delete(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_can_delete_non_completed_booking(self):
        """Контрольный тест — удаление не завершённых броней по-прежнему работает как раньше."""
        booking = self._make_completed_booking(status='confirmed')
        resp = self.client.delete(f'/api/v1/bookings/{booking.id}/')
        self.assertEqual(resp.status_code, 204, resp.data)

    def test_superuser_can_edit_completed_booking(self):
        superuser = create_active_user('completed_lock_superuser', tariff=self.trial)
        superuser.is_superuser = True
        superuser.save()
        booking = self._make_completed_booking()

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(superuser))
        resp = self.client.patch(
            f'/api/v1/bookings/{booking.id}/', data={'comment': 'fixed by support'}, format='json',
            HTTP_X_ACT_AS_USER=str(self.owner.id),
        )
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_owner_can_still_record_manual_payment_on_completed_booking(self):
        booking = self._make_completed_booking(total_price=Decimal('1000'))
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/record_manual_payment/', data={
            'amount': '500.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)


class TimezoneAwareCheckInOutTests(APITestCase):
    """
    check_in/check_out сравнивают дату заезда/выезда в часовом поясе
    КОНКРЕТНОГО отеля (core.tz.local_today), не в UTC и не в глобальном
    TIME_ZONE ('Europe/Moscow') — Россия покрывает 11 часовых зон, и отель,
    например, во Владивостоке (UTC+10) "переходит на новые сутки" на 7
    часов раньше Москвы (UTC+3) и на 10 часов раньше UTC.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('tz_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.user, name='H', address='A', city='Владивосток', country='RU',
            timezone='Asia/Vladivostok',
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 7, 27), check_out=date(2026, 7, 31),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )

    def test_check_in_allowed_when_already_next_day_in_hotel_timezone(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        # 20:00 UTC 26 июля: в Москве (TIME_ZONE проекта) ещё 26-е (23:00),
        # а во Владивостоке (UTC+10) уже 06:00 27-го — дата заезда наступила
        # там, но не в Москве/UTC. Контрольная проверка ниже подтверждает,
        # что этот момент действительно "ещё 26-е" по Москве — старая
        # реализация (timezone.now().date(), UTC) отклонила бы заселение.
        frozen_now = datetime(2026, 7, 26, 20, 0, tzinfo=ZoneInfo('UTC'))
        self.assertEqual(frozen_now.astimezone(ZoneInfo('Europe/Moscow')).date(), date(2026, 7, 26))
        self.assertEqual(frozen_now.astimezone(ZoneInfo('Asia/Vladivostok')).date(), date(2026, 7, 27))

        with patch('django.utils.timezone.now', return_value=frozen_now):
            resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['actual_check_in_at'])

    def test_check_out_still_rejected_before_checkout_date_in_hotel_timezone(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        # Тот же принцип, но проверяем, что проверка не стала "слишком
        # щедрой" — 20:00 UTC 30 июля это 06:00 31-го во Владивостоке, ещё
        # не сама дата выезда (31 июля наступает там в 14:00 UTC 30-го).
        frozen_now = datetime(2026, 7, 30, 10, 0, tzinfo=ZoneInfo('UTC'))
        self.assertEqual(frozen_now.astimezone(ZoneInfo('Asia/Vladivostok')).date(), date(2026, 7, 30))

        with patch('django.utils.timezone.now', return_value=frozen_now):
            self.client.post(f'/api/v1/bookings/{self.booking.id}/check_in/')
            resp = self.client.post(f'/api/v1/bookings/{self.booking.id}/check_out/')
        self.assertEqual(resp.status_code, 400, resp.data)


class CompletePastBookingsCommandTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('complete_cmd_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

    def _booking(self, check_out, status, paid=True, actual_check_in_at=None):
        booking = Booking.objects.create(
            unit=self.unit, check_in=check_out - timedelta(days=2), check_out=check_out,
            guests_count=1, is_manual=True, total_price=1000, status=status,
            actual_check_in_at=actual_check_in_at,
        )
        if paid:
            Payment.objects.create(
                user=self.user, booking=booking, amount=1000, payment_type='manual',
                status='paid', customer_email='guest@test.local',
            )
        return booking

    def test_confirmed_past_booking_completed(self):
        today = timezone.now().date()
        past = self._booking(today - timedelta(days=1), 'confirmed')
        future = self._booking(today + timedelta(days=5), 'confirmed')
        pending_past = self._booking(today - timedelta(days=1), 'pending')

        call_command('complete_past_bookings')

        past.refresh_from_db()
        future.refresh_from_db()
        pending_past.refresh_from_db()
        self.assertEqual(past.status, 'completed')
        self.assertEqual(future.status, 'confirmed')
        self.assertEqual(pending_past.status, 'pending')  # pending не трогаем

    def test_past_booking_with_outstanding_balance_not_completed(self):
        """Остаток к оплате блокирует автозавершение — владелец должен разобраться сам."""
        today = timezone.now().date()
        unpaid = self._booking(today - timedelta(days=1), 'confirmed', paid=False)

        call_command('complete_past_bookings')

        unpaid.refresh_from_db()
        self.assertEqual(unpaid.status, 'confirmed')

    def test_completion_backfills_check_in_when_missing(self):
        """Если владелец не отметил заселение — автозавершение проставляет и заселение, и выселение."""
        today = timezone.now().date()
        past = self._booking(today - timedelta(days=1), 'confirmed', actual_check_in_at=None)

        call_command('complete_past_bookings')

        past.refresh_from_db()
        self.assertEqual(past.status, 'completed')
        self.assertIsNotNone(past.actual_check_in_at)
        self.assertIsNotNone(past.actual_check_out_at)

    def test_completion_preserves_existing_check_in(self):
        """Если заселение уже было отмечено вручную — эта отметка не перезаписывается, довыставляется только выселение."""
        today = timezone.now().date()
        checked_in_at = timezone.now() - timedelta(days=1, hours=2)
        past = self._booking(today - timedelta(days=1), 'confirmed', actual_check_in_at=checked_in_at)

        call_command('complete_past_bookings')

        past.refresh_from_db()
        self.assertEqual(past.status, 'completed')
        self.assertEqual(past.actual_check_in_at, checked_in_at)
        self.assertIsNotNone(past.actual_check_out_at)


class BookingExportCsvTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('export_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )

    def test_export_returns_csv(self):
        resp = self.client.get('/api/v1/bookings/export/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/csv')
        content = b''.join(resp.streaming_content) if resp.streaming else resp.content
        self.assertIn(self.unit.name.encode('utf-8'), content)

    def test_export_shows_main_guest_name_via_booking_guests(self):
        """Регрессия: раньше колонка "Гость" читала мёртвое Booking.guest и была всегда пустой."""
        guest = Guest.objects.create(
            created_by=self.user, first_name='Иван', last_name='Петров',
            email='petrov_export@test.local', phone='+79990000000',
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)

        resp = self.client.get('/api/v1/bookings/export/')
        content = b''.join(resp.streaming_content) if resp.streaming else resp.content
        self.assertIn('Петров'.encode('utf-8'), content)

    def test_guests_export_includes_document_fields(self):
        self.user.child_price_age_from = 0
        self.user.child_price_age_to = 12
        self.user.save(update_fields=['child_price_age_from', 'child_price_age_to'])
        rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-05', 1000, use_child_pricing=True, pricing_mode='per_guest',
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=2, is_manual=True, total_price=1000, status='confirmed',
        )
        guest = Guest.objects.create(
            created_by=self.user, first_name='Иван', last_name='Петров', middle_name='Иванович',
            email='petrov_guests_export@test.local', phone='+79990000000',
            date_of_birth=date(1990, 5, 20), gender='male', citizenship='Россия',
            document_type='passport_rf', document_number='1234 567890', document_issue_date=date(2015, 1, 10),
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        BookingGuest.objects.create(booking=booking, child_age=7)  # ребёнок без профиля

        resp = self.client.get('/api/v1/bookings/guests_export/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/csv')
        content = (b''.join(resp.streaming_content) if resp.streaming else resp.content).decode('utf-8')
        self.assertIn('Петров', content)
        self.assertIn('1234 567890', content)
        self.assertIn(booking.booking_number, content)
        # ребёнок без профиля — строка есть (возраст), но без ФИО/документа
        self.assertIn('7', content)

    def test_guests_export_respects_owner_scoping(self):
        other_owner = create_active_user('other_export_owner', tariff=self.trial)
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_unit = Unit.objects.create(hotel=other_hotel, name='OR', adult_capacity=2)
        other_booking = Booking.objects.create(
            unit=other_unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 2),
            guests_count=1, is_manual=True, total_price=500, status='confirmed',
        )
        other_guest = Guest.objects.create(
            created_by=other_owner, first_name='Чужой', last_name='Гость',
            email='foreign_guest@test.local', phone='+79990000000',
        )
        BookingGuest.objects.create(booking=other_booking, guest=other_guest, is_main=True)

        resp = self.client.get('/api/v1/bookings/guests_export/')
        content = (b''.join(resp.streaming_content) if resp.streaming else resp.content).decode('utf-8')
        self.assertNotIn('Чужой', content)


class GuestSearchAndOrderingTests(APITestCase):
    """Автокомплит гостей (search) и сортировка списков (?ordering=)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('guest_search_user', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        Guest.objects.create(
            created_by=self.user, first_name='Алексей', last_name='Смирнов',
            email='smirnov@test.local', phone='+79990001122',
        )
        Guest.objects.create(
            created_by=self.user, first_name='Ольга', last_name='Иванова',
            email='ivanova@test.local', phone='+79990003344',
        )

    def test_guest_search_by_last_name(self):
        resp = self.client.get('/api/v1/guests/?search=Смирнов')
        self.assertEqual(resp.status_code, 200)
        names = [g['last_name'] for g in resp.data['results']]
        self.assertEqual(names, ['Смирнов'])

    def test_guest_search_by_email(self):
        resp = self.client.get('/api/v1/guests/?search=ivanova')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['results']), 1)
        self.assertEqual(resp.data['results'][0]['email'], 'ivanova@test.local')

    def test_guest_ordering_by_last_name(self):
        resp = self.client.get('/api/v1/guests/?ordering=last_name')
        self.assertEqual(resp.status_code, 200)
        names = [g['last_name'] for g in resp.data['results']]
        self.assertEqual(names, ['Иванова', 'Смирнов'])

    def test_booking_ordering_by_total_price(self):
        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        Booking.objects.create(
            unit=unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 2),
            guests_count=1, is_manual=True, total_price=5000, status='confirmed',
        )
        Booking.objects.create(
            unit=unit, check_in=date(2026, 8, 3), check_out=date(2026, 8, 4),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )
        resp = self.client.get('/api/v1/bookings/?ordering=total_price')
        self.assertEqual(resp.status_code, 200)
        prices = [float(b['total_price']) for b in resp.data['results']]
        self.assertEqual(prices, [1000.0, 5000.0])


class BookingOccupancyApiTests(APITestCase):
    """GET /api/v1/bookings/occupancy/ — занятость по дням по всем юнитам владельца, без цен/тарифа."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('occupancy_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit1 = Unit.objects.create(hotel=self.hotel, name='R1', adult_capacity=2)
        self.unit2 = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_requires_date_range(self):
        resp = self.client.get('/api/v1/bookings/occupancy/')
        self.assertEqual(resp.status_code, 400)

    def test_returns_dense_grid_with_booking_details(self):
        guest = Guest.objects.create(
            created_by=self.owner, first_name='Пётр', last_name='Петров',
            email='petrov@test.local', phone='+79990005566',
        )
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 2), check_out=date(2026, 8, 4),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        unit1_days = resp.data[self.unit1.id]
        # каждый день диапазона присутствует в ответе (плотная сетка), даже если свободен
        self.assertEqual(set(unit1_days.keys()), {
            '2026-08-01', '2026-08-02', '2026-08-03', '2026-08-04', '2026-08-05',
        })
        self.assertIsNone(unit1_days['2026-08-01'])
        occupied = unit1_days['2026-08-02']
        self.assertEqual(occupied['booking_id'], booking.id)
        self.assertEqual(occupied['guest_name'], guest.get_full_name())
        self.assertEqual(occupied['status'], 'confirmed')
        self.assertEqual(float(occupied['amount_due']), 1000.0)  # ничего не оплачено
        self.assertTrue(occupied['guests_need_reconciliation'])  # у guest нет document_type/document_number
        self.assertIsNotNone(unit1_days['2026-08-03'])
        self.assertIsNone(unit1_days['2026-08-04'])  # check_out — уже свободно

        # второй юнит без броней — тоже в ответе, весь диапазон свободен
        unit2_days = resp.data[self.unit2.id]
        self.assertTrue(all(v is None for v in unit2_days.values()))

    def test_amount_due_reflects_partial_payment(self):
        from payments.models import Payment

        guest = Guest.objects.create(
            created_by=self.owner, first_name='Anna', last_name='Ivanova',
            email='ivanova@test.local', phone='+79990001122',
        )
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 2), check_out=date(2026, 8, 4),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
        Payment.objects.create(
            user=self.owner, booking=booking, amount=400, payment_type='manual',
            status='paid', customer_email='ivanova@test.local',
        )

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        occupied = resp.data[self.unit1.id]['2026-08-02']
        self.assertEqual(float(occupied['amount_due']), 600.0)

    def test_guests_need_reconciliation_false_when_fully_matched_and_documented(self):
        guest = Guest.objects.create(
            created_by=self.owner, first_name='Olga', last_name='Sidorova',
            email='sidorova@test.local', phone='+79990003344',
            middle_name='-', date_of_birth=date(1990, 1, 1), gender='female', citizenship='Россия',
            document_type='passport_rf', document_number='1234 567890', document_issue_date=date(2015, 1, 1),
        )
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 2), check_out=date(2026, 8, 4),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        occupied = resp.data[self.unit1.id]['2026-08-02']
        self.assertFalse(occupied['guests_need_reconciliation'])

    def test_guests_need_reconciliation_true_when_registered_count_mismatches(self):
        """guests_count=2, но заведён только 1 гость (с полными документами) — всё равно нужна сверка."""
        guest = Guest.objects.create(
            created_by=self.owner, first_name='Igor', last_name='Volkov',
            email='volkov@test.local', phone='+79990007788',
            document_type='passport_rf', document_number='1111 222222',
        )
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 2), check_out=date(2026, 8, 4),
            guests_count=2, is_manual=True, total_price=1000, status='confirmed',
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        occupied = resp.data[self.unit1.id]['2026-08-02']
        self.assertTrue(occupied['guests_need_reconciliation'])

    def test_unit_ids_narrows_scope(self):
        resp = self.client.get(
            f'/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-02&unit_ids={self.unit1.id}'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn(self.unit1.id, resp.data)
        self.assertNotIn(self.unit2.id, resp.data)

    def test_manager_only_sees_owner_units_not_other_owners(self):
        other_owner = create_active_user('other_occupancy_owner', tariff=self.trial)
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_unit = Unit.objects.create(hotel=other_hotel, name='OR', adult_capacity=2)

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-02')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertNotIn(other_unit.id, resp.data)

    def test_checkout_day_occupied_and_flagged_with_approved_late_checkout(self):
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 2), check_out=date(2026, 8, 4),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
            requested_late_checkout=True,
        )

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        unit1_days = resp.data[self.unit1.id]
        # без исправления check_out ('2026-08-04') всегда был бы None ("уже свободно")
        occupied = unit1_days['2026-08-04']
        self.assertIsNotNone(occupied)
        self.assertEqual(occupied['booking_id'], booking.id)
        self.assertTrue(occupied['requested_late_checkout'])
        self.assertFalse(occupied['requested_early_checkin'])
        self.assertIsNone(unit1_days['2026-08-05'])  # день после — уже точно свободен

    def test_day_before_checkin_stays_free_with_approved_early_checkin(self):
        """requested_early_checkin не добавляет отдельного занятого дня — конфликт,
        который он создаёт, приходится на сам check_in (и так уже занят как обычная
        первая ночь), а не на день перед ним."""
        booking = Booking.objects.create(
            unit=self.unit1, check_in=date(2026, 8, 4), check_out=date(2026, 8, 6),
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
            requested_early_checkin=True,
        )

        resp = self.client.get('/api/v1/bookings/occupancy/?start_date=2026-08-01&end_date=2026-08-05')
        self.assertEqual(resp.status_code, 200, resp.data)
        unit1_days = resp.data[self.unit1.id]
        self.assertIsNone(unit1_days['2026-08-03'])  # день до заезда свободен

        occupied = unit1_days['2026-08-04']
        self.assertIsNotNone(occupied)  # check_in занят как обычно
        self.assertEqual(occupied['booking_id'], booking.id)
        self.assertTrue(occupied['requested_early_checkin'])


class BookingNumberTests(APITestCase):
    """booking_number — случайный уникальный номер формата BK-<год>-<6 цифр>."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('booking_number_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def _create_manual_booking(self, **kwargs):
        defaults = dict(
            unit=self.unit, check_in=date(2026, 9, 1), check_out=date(2026, 9, 3),
            guests_count=1, is_manual=True, total_price=1000,
        )
        defaults.update(kwargs)
        return Booking.objects.create(**defaults)

    def test_booking_number_assigned_on_create_with_expected_format(self):
        booking = self._create_manual_booking()
        self.assertRegex(booking.booking_number, r'^BK-\d{4}-\d{6}$')
        self.assertEqual(booking.booking_number.split('-')[1], str(timezone.now().year))

    def test_booking_number_is_unique_across_bookings(self):
        numbers = {
            self._create_manual_booking(check_in=date(2026, 9, d), check_out=date(2026, 9, d + 1)).booking_number
            for d in range(1, 6)
        }
        self.assertEqual(len(numbers), 5)

    def test_booking_number_is_read_only_in_api(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'bn@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
            'booking_number': 'BK-0000-000001',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertNotEqual(resp.data['booking_number'], 'BK-0000-000001')
        self.assertRegex(resp.data['booking_number'], r'^BK-\d{4}-\d{6}$')

    def test_generate_booking_number_retries_on_collision(self):
        self._create_manual_booking(booking_number=f'BK-{timezone.now().year}-000001')
        with patch('bookings.models.random.randint', side_effect=[1, 2]):
            generated = Booking.generate_booking_number()
        self.assertEqual(generated, f'BK-{timezone.now().year}-000002')


class BookingPricingAvailabilityApiTests(APITestCase):
    """
    GET /api/v1/bookings/pricing_availability/ — true, если хотя бы один
    привязанный тариф на дату имеет цену и не закрыт для продаж (OR по всем
    тарифам юнита).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('pricing_avail_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_requires_date_range(self):
        resp = self.client.get('/api/v1/bookings/pricing_availability/')
        self.assertEqual(resp.status_code, 400)

    def test_unit_with_no_rate_plan_is_all_false(self):
        resp = self.client.get(
            '/api/v1/bookings/pricing_availability/?start_date=2026-08-01&end_date=2026-08-03'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        days = resp.data[self.unit.id]
        self.assertEqual(set(days.keys()), {'2026-08-01', '2026-08-02', '2026-08-03'})
        self.assertTrue(all(v is False for v in days.values()))

    def test_priced_dates_are_true_others_false(self):
        make_rate_plan_with_price(self.owner, self.unit, '2026-08-01', '2026-08-02', 1000)
        resp = self.client.get(
            '/api/v1/bookings/pricing_availability/?start_date=2026-08-01&end_date=2026-08-03'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        days = resp.data[self.unit.id]
        self.assertTrue(days['2026-08-01'])
        self.assertTrue(days['2026-08-02'])
        self.assertFalse(days['2026-08-03'])

    def test_sales_closed_on_one_tariff_but_open_on_another_is_true(self):
        from rateplans.models import RatePlanUnit, set_restriction

        rate_plan_a = make_rate_plan_with_price(self.owner, self.unit, '2026-08-01', '2026-08-03', 1000)
        rpu_a = RatePlanUnit.objects.get(rate_plan=rate_plan_a, unit=self.unit)
        set_restriction(rpu_a, date(2026, 8, 1), date(2026, 8, 3), sales_closed=True)
        # Второй тариф без ограничений — юнит всё равно доступен по нему.
        make_rate_plan_with_price(self.owner, self.unit, '2026-08-01', '2026-08-03', 900, name='second')

        resp = self.client.get(
            '/api/v1/bookings/pricing_availability/?start_date=2026-08-01&end_date=2026-08-03'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(all(resp.data[self.unit.id].values()))

    def test_sales_closed_on_all_tariffs_is_false(self):
        from rateplans.models import RatePlanUnit, set_restriction

        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-08-01', '2026-08-03', 1000)
        rpu = RatePlanUnit.objects.get(rate_plan=rate_plan, unit=self.unit)
        set_restriction(rpu, date(2026, 8, 1), date(2026, 8, 3), sales_closed=True)

        resp = self.client.get(
            '/api/v1/bookings/pricing_availability/?start_date=2026-08-01&end_date=2026-08-03'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(any(resp.data[self.unit.id].values()))

    def test_unit_ids_narrows_scope(self):
        other_unit = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        resp = self.client.get(
            f'/api/v1/bookings/pricing_availability/'
            f'?start_date=2026-08-01&end_date=2026-08-01&unit_ids={self.unit.id}'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn(self.unit.id, resp.data)
        self.assertNotIn(other_unit.id, resp.data)

    def test_manager_only_sees_owner_units_not_other_owners(self):
        other_owner = create_active_user('other_pricing_avail_owner', tariff=self.trial)
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_unit = Unit.objects.create(hotel=other_hotel, name='OR', adult_capacity=2)

        resp = self.client.get(
            '/api/v1/bookings/pricing_availability/?start_date=2026-08-01&end_date=2026-08-01'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertNotIn(other_unit.id, resp.data)


class ExpireUnpaidBookingsTests(APITestCase):
    """
    expire_unpaid_bookings() — awaiting_payment брони с истёкшим таймаутом
    провайдера (PaymentProvider.payment_link_ttl_minutes) отменяются
    автоматически, с cancellation_reason='expired'.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('expire_unpaid_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='expire@test.local', phone='+79990000000'
        )
        self.provider = PaymentProvider.objects.create(
            name='Expire Test Provider', slug='__test_expire_provider__', is_active=True, is_default=True,
            payment_link_ttl_minutes=30,
        )
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-08-01', '2026-08-05', 1000)

    def _booking(self, **kwargs):
        defaults = dict(
            unit=self.unit, rate_plan=self.rate_plan, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=1, is_manual=False, total_price=Decimal('1000'), status='awaiting_payment',
        )
        defaults.update(kwargs)
        booking = Booking.objects.create(**defaults)
        BookingGuest.objects.create(booking=booking, guest=self.guest, is_main=True)
        return booking

    def _backdate(self, obj, minutes_ago):
        type(obj).objects.filter(pk=obj.pk).update(
            created_at=timezone.now() - timedelta(minutes=minutes_ago)
        )
        obj.refresh_from_db()

    def test_stale_payment_past_provider_ttl_expires_booking(self):
        from bookings.services import expire_unpaid_bookings

        booking = self._booking()
        payment = Payment.objects.create(
            user=self.owner, booking=booking, provider=self.provider,
            amount=Decimal('1000'), payment_type='service_fee', status='created',
            customer_email='expire@test.local',
        )
        self._backdate(payment, minutes_ago=31)

        expired = expire_unpaid_bookings()

        self.assertEqual([b.id for b in expired], [booking.id])
        booking.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(booking.status, 'canceled')
        self.assertEqual(booking.cancellation_reason, 'expired')
        self.assertEqual(payment.status, 'canceled')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('оплата не поступила', mail.outbox[0].subject.lower())

    def test_payment_within_ttl_not_touched(self):
        from bookings.services import expire_unpaid_bookings

        booking = self._booking()
        Payment.objects.create(
            user=self.owner, booking=booking, provider=self.provider,
            amount=Decimal('1000'), payment_type='service_fee', status='created',
            customer_email='expire@test.local',
        )

        expired = expire_unpaid_bookings()

        self.assertEqual(expired, [])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'awaiting_payment')

    def test_no_payment_at_all_uses_default_provider_ttl_from_booking_created_at(self):
        from bookings.services import expire_unpaid_bookings

        booking = self._booking()
        self._backdate(booking, minutes_ago=31)

        expired = expire_unpaid_bookings()

        self.assertEqual([b.id for b in expired], [booking.id])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'canceled')
        self.assertEqual(booking.cancellation_reason, 'expired')

    def test_no_payment_and_no_default_provider_is_left_untouched(self):
        from bookings.services import expire_unpaid_bookings

        self.provider.is_default = False
        self.provider.save(update_fields=['is_default'])
        booking = self._booking()
        self._backdate(booking, minutes_ago=60)

        expired = expire_unpaid_bookings()

        self.assertEqual(expired, [])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'awaiting_payment')

    def test_confirmed_booking_not_touched_regardless_of_age(self):
        from bookings.services import expire_unpaid_bookings

        booking = self._booking(status='confirmed')
        self._backdate(booking, minutes_ago=1000)

        expired = expire_unpaid_bookings()

        self.assertEqual(expired, [])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'confirmed')

    def test_paid_payment_does_not_count_as_pending_for_ttl(self):
        """Уже оплаченный платёж не должен считаться «зависшей ссылкой» — иначе только что
        оплаченная (payment_type=service_fee → pending) бронь не должна тут вообще фигурировать,
        но если по какой-то причине статус брони остался awaiting_payment, paid-платёж не в счёт."""
        from bookings.services import expire_unpaid_bookings

        booking = self._booking()
        payment = Payment.objects.create(
            user=self.owner, booking=booking, provider=self.provider,
            amount=Decimal('1000'), payment_type='service_fee', status='paid', paid_at=timezone.now(),
            customer_email='expire@test.local',
        )
        self._backdate(payment, minutes_ago=60)
        # created_at брони — свежий, а платёж старый и уже paid: раз paid-платёж не считается
        # "зависшим", логика падает на дефолтный провайдер + booking.created_at (свежий) → не истекло.
        expired = expire_unpaid_bookings()

        self.assertEqual(expired, [])
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'awaiting_payment')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')  # не тронут


class BookingSurvivesPriceRemovalAfterCreationTests(APITestCase):
    """
    Регрессия: Booking.save() безусловно вызывает full_clean() → clean(), а
    clean() перепроверял покрытие ценой на КАЖДЫЙ save(), не только при
    создании. Если цену на период после создания брони удаляли/чистили
    (например, через set_prices с price=null), любой следующий save()
    (confirm/cancel/check_in и т.п.) падал с "не продаётся по тарифу", хотя
    на момент создания всё было корректно — бронь становилась навечно
    неотменяемой. Проверяем, что статус-переходы работают даже после того,
    как цена исчезла.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('price_removed_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def _create_booking(self):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'price_removed@test.local', 'phone': '+79990000000'
        }, format='json')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        return Booking.objects.get(id=resp.data['id'])

    def _clear_price(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.rate_plan.id}/set_prices/', data={
            'start_date': '2026-09-01', 'end_date': '2026-09-05', 'price': None,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_cancel_succeeds_after_price_cleared(self):
        booking = self._create_booking()
        self._clear_price()

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'canceled')

    def test_confirm_succeeds_after_price_cleared(self):
        booking = self._create_booking()
        self._clear_price()

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/confirm/')
        self.assertEqual(resp.status_code, 200, resp.data)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'confirmed')

    def test_check_in_succeeds_after_price_cleared(self):
        booking = self._create_booking()
        confirm_resp = self.client.post(f'/api/v1/bookings/{booking.id}/confirm/')
        self.assertEqual(confirm_resp.status_code, 200, confirm_resp.data)
        self._clear_price()

        # Дата заезда по брони (2026-09-01) в будущем относительно "сегодня" —
        # для этого теста дата не важна (проверяем переживание удаления цены,
        # не проверку "не раньше даты заезда"), поэтому сдвигаем на сегодня.
        booking.check_in = date.today()
        booking.save(update_fields=['check_in'])

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/check_in/')
        self.assertEqual(resp.status_code, 200, resp.data)
        booking.refresh_from_db()
        self.assertIsNotNone(booking.actual_check_in_at)

    def test_add_guest_succeeds_after_price_cleared(self):
        booking = self._create_booking()
        self._clear_price()
        other_guest = self.client.post('/api/v1/guests/', data={
            'first_name': 'Second', 'last_name': 'Guest', 'email': 'second_guest@test.local', 'phone': '+79990000000'
        }, format='json').data

        resp = self.client.post(
            f'/api/v1/bookings/{booking.id}/add_guest/', data={'guest_id': other_guest['id']}, format='json'
        )
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_direct_orm_creation_still_blocked_without_price(self):
        """Проверка при создании (self.pk is None) — не сломана, работает как раньше."""
        from django.core.exceptions import ValidationError

        empty_rate_plan = make_rate_plan(self.owner, self.unit, name='__no_price__')
        with self.assertRaises(ValidationError):
            Booking.objects.create(
                unit=self.unit, rate_plan=empty_rate_plan,
                check_in=date(2026, 9, 1), check_out=date(2026, 9, 3), guests_count=1,
            )


class GuestRegistrationStatusTests(APITestCase):
    """
    guest_registration_status в BookingSerializer — полнота состава гостей
    (для уведомления МВД): сколько ожидается по guests_count, сколько
    заведено фактически, у скольких именных гостей не хватает документа.
    Не блокирует ни одно действие — только информирует.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guest_reg_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=4)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        self.booking = Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5),
            guests_count=3, is_manual=True, total_price=1000, status='confirmed',
        )

    def _status(self):
        resp = self.client.get(f'/api/v1/bookings/{self.booking.id}/')
        self.assertEqual(resp.status_code, 200, resp.data)
        return resp.data['guest_registration_status']

    def test_missing_guests_when_none_registered(self):
        status_data = self._status()
        self.assertEqual(status_data['expected_guests'], 3)
        self.assertEqual(status_data['registered_guests'], 0)
        self.assertEqual(status_data['missing_guests'], 3)
        self.assertEqual(status_data['guests_without_documents'], 0)
        self.assertFalse(status_data['ready_for_registration'])

    def test_named_guest_without_document_is_flagged(self):
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='reg1@test.local', phone='+79990000000',
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)

        status_data = self._status()
        self.assertEqual(status_data['registered_guests'], 1)
        self.assertEqual(status_data['missing_guests'], 2)
        self.assertEqual(status_data['guests_without_documents'], 1)
        self.assertFalse(status_data['ready_for_registration'])

    def test_child_without_profile_not_counted_as_missing_document(self):
        self.owner.child_price_age_from = 0
        self.owner.child_price_age_to = 12
        self.owner.save(update_fields=['child_price_age_from', 'child_price_age_to'])
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-08-01', '2026-08-05', 1000, use_child_pricing=True, pricing_mode='per_guest',
        )
        self.booking.rate_plan = rate_plan
        self.booking.save()

        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='reg2@test.local', phone='+79990000000',
            middle_name='-', date_of_birth=date(1990, 1, 1), gender='male', citizenship='Россия',
            document_type='passport_rf', document_number='123', document_issue_date=date(2015, 1, 1),
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        BookingGuest.objects.create(booking=self.booking, child_age=5)
        BookingGuest.objects.create(booking=self.booking, child_age=8)

        status_data = self._status()
        self.assertEqual(status_data['registered_guests'], 3)
        self.assertEqual(status_data['missing_guests'], 0)
        # дети без профиля не считаются "без документа" — у них его в принципе не может быть
        self.assertEqual(status_data['guests_without_documents'], 0)
        self.assertTrue(status_data['ready_for_registration'])

    def test_ready_when_all_named_guests_have_documents(self):
        for i in range(3):
            guest = Guest.objects.create(
                created_by=self.owner, first_name=f'G{i}', last_name='B', email=f'reg3_{i}@test.local', phone='+79990000000',
                middle_name='-', date_of_birth=date(1990, 1, 1), gender='male', citizenship='Россия',
                document_type='passport_rf', document_number=f'00{i}', document_issue_date=date(2015, 1, 1),
            )
            BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=(i == 0))

        status_data = self._status()
        self.assertTrue(status_data['ready_for_registration'])

    def test_not_ready_when_named_guest_missing_non_document_field(self):
        """document_type/document_number заполнены и мест хватает, но не хватает другого поля (citizenship) — всё равно не готово."""
        for i in range(3):
            extra = {} if i == 0 else dict(citizenship='Россия')
            guest = Guest.objects.create(
                created_by=self.owner, first_name=f'G{i}', last_name='B', email=f'reg7_{i}@test.local',
                phone='+79990000000', middle_name='-', date_of_birth=date(1990, 1, 1), gender='male',
                document_type='passport_rf', document_number=f'00{i}', document_issue_date=date(2015, 1, 1),
                **extra,  # у первого гостя (i=0) сознательно не заполнено citizenship
            )
            BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=(i == 0))

        status_data = self._status()
        self.assertEqual(status_data['registered_guests'], 3)
        self.assertEqual(status_data['missing_guests'], 0)
        self.assertEqual(status_data['guests_without_documents'], 1)
        self.assertFalse(status_data['ready_for_registration'])


    def test_guests_need_reconciliation_true_when_not_ready(self):
        """Никого не завели — ready_for_registration=False → нужна сверка."""
        resp = self.client.get(f'/api/v1/bookings/{self.booking.id}/')
        self.assertTrue(resp.data['guests_need_reconciliation'])

    def test_guests_need_reconciliation_false_when_fully_matched_and_documented(self):
        for i in range(3):
            guest = Guest.objects.create(
                created_by=self.owner, first_name=f'G{i}', last_name='B', email=f'reg5_{i}@test.local',
                phone='+79990000000', middle_name='-', date_of_birth=date(1990, 1, 1), gender='male',
                citizenship='Россия', document_type='passport_rf', document_number=f'00{i}',
                document_issue_date=date(2015, 1, 1),
            )
            BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=(i == 0))

        resp = self.client.get(f'/api/v1/bookings/{self.booking.id}/')
        self.assertFalse(resp.data['guests_need_reconciliation'])

    def test_guests_need_reconciliation_true_when_overregistered(self):
        """
        guests_count=3, а заведено 4 (с полными данными) — missing_guests
        капается по 0, поэтому ready_for_registration был бы True, но флаг
        всё равно должен поймать несовпадение количества.
        """
        for i in range(4):
            guest = Guest.objects.create(
                created_by=self.owner, first_name=f'G{i}', last_name='B', email=f'reg6_{i}@test.local',
                phone='+79990000000', middle_name='-', date_of_birth=date(1990, 1, 1), gender='male',
                citizenship='Россия', document_type='passport_rf', document_number=f'00{i}',
                document_issue_date=date(2015, 1, 1),
            )
            BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=(i == 0))

        resp = self.client.get(f'/api/v1/bookings/{self.booking.id}/')
        self.assertTrue(resp.data['guest_registration_status']['ready_for_registration'])  # сам по себе не ловит
        self.assertTrue(resp.data['guests_need_reconciliation'])  # а сведённый флаг — ловит


class BookingCreateUnnamedGuestSlotTests(APITestCase):
    """
    "Безымянный" слот в guests (элемент без guest_id и без child_age) —
    доп. взрослый, для которого фронт ещё не завёл профиль (см.
    BookingFormModal.tsx на фронте — там такие слоты уже отправлялись в
    расчёте на это поведение). Раньше такой слот проходил validate(), но
    падал в BookingGuest.clean() УЖЕ ПОСЛЕ создания Booking, оставляя бронь
    в БД с ценой/guests_count на N гостей, но неполным составом
    booking_guests.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('unnamed_slot_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=4, child_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Main', 'last_name': 'Guest', 'email': 'unnamed1@test.local', 'phone': '+79990000000',
        }, format='json')
        self.guest_id = guest_resp.data['id']

    def test_empty_guest_slot_creates_booking_without_extra_booking_guest(self):
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-05', 5000, pricing_mode='per_guest',
        )
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': self.guest_id}, {}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        # 2 взрослых (1 именованный + 1 безымянный слот) x 5000 x 4 суток
        self.assertEqual(booking.total_price, Decimal('40000'))
        self.assertEqual(booking.guests_count, 2)
        self.assertEqual(booking.booking_guests.count(), 1)  # только именованный

        status_data = self.client.get(f'/api/v1/bookings/{booking.id}/').data
        self.assertEqual(status_data['guest_registration_status']['missing_guests'], 1)
        self.assertTrue(status_data['guests_need_reconciliation'])

    def test_empty_guest_slot_counted_in_occupancy(self):
        small_unit = Unit.objects.create(hotel=self.hotel, name='Small', adult_capacity=1)
        rate_plan = make_rate_plan_with_price(self.owner, small_unit, '2026-09-01', '2026-09-05', 1000)
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': small_unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': self.guest_id}, {}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05',
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('взрослых мест', str(resp.data))

    def test_multiple_empty_slots_and_child_combine_correctly(self):
        """3 взрослых (1 именованный + 2 безымянных) + 1 ребёнок — как в BookingFormModal.tsx."""
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-05', 1000, pricing_mode='per_guest',
            use_child_pricing=True,
        )
        self.owner.child_price_age_from = 0
        self.owner.child_price_age_to = 12
        self.owner.save(update_fields=['child_price_age_from', 'child_price_age_to'])

        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id,
            'guests': [{'guest_id': self.guest_id}, {}, {}, {'child_age': 8}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.guests_count, 4)
        # 3 взрослых x 1000 x 4 суток + ребёнок по полной цене (child_price не задан)
        self.assertEqual(booking.total_price, Decimal('16000'))
        # именованные: основной гость + ребёнок = 2 (2 безымянных слота без BookingGuest)
        self.assertEqual(booking.booking_guests.count(), 2)


class GuestExtendedFieldsTests(APITestCase):
    """Новые поля Guest (для МВД): middle_name, date_of_birth, gender, citizenship, document_issue_date."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guest_fields_owner', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_create_guest_with_all_new_fields(self):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Иван', 'last_name': 'Петров', 'middle_name': 'Иванович',
            'email': 'ivan@test.local', 'phone': '+79990000000',
            'date_of_birth': '1990-05-20', 'gender': 'male', 'citizenship': 'Россия',
            'document_type': 'passport_rf', 'document_number': '1234 567890',
            'document_issue_date': '2015-01-10',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['middle_name'], 'Иванович')
        self.assertEqual(resp.data['date_of_birth'], '1990-05-20')
        self.assertEqual(resp.data['gender'], 'male')
        self.assertEqual(resp.data['citizenship'], 'Россия')
        self.assertEqual(resp.data['document_issue_date'], '2015-01-10')

    def test_future_date_of_birth_rejected(self):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a@test.local', 'phone': '+79990000000',
            'date_of_birth': '2100-01-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_future_document_issue_date_rejected(self):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a@test.local', 'phone': '+79990000000',
            'document_type': 'passport_rf', 'document_number': '123',
            'document_issue_date': '2100-01-01',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_all_new_fields_optional(self):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a2@test.local', 'phone': '+79990000000',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_garbage_phone_rejected(self):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a3@test.local', 'phone': 'not-a-phone',
        }, format='json')
        self.assertEqual(resp.status_code, 400)


class BookingCreatedAtFilterTests(APITestCase):
    """
    BookingFilter.created_at_after/before — в отличие от check_in_after/before
    (DateField), created_at — DateTimeField, поэтому фильтр должен сравнивать
    по календарной дате (__date), а не по точному datetime — иначе lte с
    датой обрезало бы по полуночи и теряло бы брони, созданные позже полуночи
    в последний день диапазона.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('created_at_filter_owner', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-05', 1000)
        self.booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-03', guests_count=1
        )
        # Поздно вечером в последний день диапазона — именно тот случай,
        # который naive gte/lte на DateTimeField обрезал бы по полуночи.
        late_created_at = timezone.make_aware(timezone.datetime(2026, 5, 15, 23, 30, 0))
        Booking.objects.filter(pk=self.booking.pk).update(created_at=late_created_at)

    def test_created_at_before_includes_bookings_created_late_in_the_day(self):
        resp = self.client.get('/api/v1/bookings/?created_at_before=2026-05-15')
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = [b['id'] for b in resp.data['results']]
        self.assertIn(self.booking.id, ids)

    def test_created_at_before_excludes_earlier_day(self):
        resp = self.client.get('/api/v1/bookings/?created_at_before=2026-05-14')
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = [b['id'] for b in resp.data['results']]
        self.assertNotIn(self.booking.id, ids)

    def test_created_at_after_includes_same_day(self):
        resp = self.client.get('/api/v1/bookings/?created_at_after=2026-05-15')
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = [b['id'] for b in resp.data['results']]
        self.assertIn(self.booking.id, ids)

    def test_created_at_after_excludes_next_day(self):
        resp = self.client.get('/api/v1/bookings/?created_at_after=2026-05-16')
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = [b['id'] for b in resp.data['results']]
        self.assertNotIn(self.booking.id, ids)
