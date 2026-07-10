from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user
from hotels.models import Hotel
from units.models import Unit, UnitPrice
from bookings.models import Guest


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
            'first_name': 'John', 'last_name': 'Doe', 'email': 'jd@test.local', 'phone': '+1'
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        guest_id = resp.data['id']

        detail = self.client.get(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(detail.status_code, 200)

    def test_guest_not_visible_to_other_user(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'John', 'last_name': 'Doe', 'email': 'jd2@test.local', 'phone': '+1'
        }, format='json')
        guest_id = resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        detail = self.client.get(f'/api/v1/guests/{guest_id}/')
        self.assertEqual(detail.status_code, 404)

    def test_guest_still_visible_after_booking_deleted(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        hotel = Hotel.objects.create(user=self.user_a, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', capacity=2)
        UnitPrice.objects.create(unit=unit, start_date='2026-09-01', end_date='2026-09-05', price=1000)

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'Ann', 'last_name': 'Lee', 'email': 'al@test.local', 'phone': '+1'
        }, format='json')
        guest_id = guest_resp.data['id']

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'guest_ids': [guest_id],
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
            'first_name': 'Foreign', 'last_name': 'Guest', 'email': 'fg@test.local', 'phone': '+1'
        }, format='json')
        foreign_guest_id = foreign_guest_resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        hotel = Hotel.objects.create(user=self.user_b, name='H2', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R2', capacity=2)

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'guest_ids': [foreign_guest_id],
            'check_in': '2026-09-01', 'check_out': '2026-09-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 400)

    def test_add_guest_action_rejects_foreign_guest(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        hotel = Hotel.objects.create(user=self.user_a, name='H3', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R3', capacity=2)
        UnitPrice.objects.create(unit=unit, start_date='2026-10-01', end_date='2026-10-05', price=1000)
        own_guest = self.client.post('/api/v1/guests/', data={
            'first_name': 'Main', 'last_name': 'Guest', 'email': 'mg@test.local', 'phone': '+1'
        }, format='json').data
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'guest_ids': [own_guest['id']],
            'check_in': '2026-10-01', 'check_out': '2026-10-05', 'guests_count': 1,
        }, format='json')
        booking_id = booking_resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_b))
        foreign_guest = Guest.objects.create(
            created_by=self.user_b, first_name='F', last_name='G', email='fg2@test.local', phone='+1'
        )

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user_a))
        resp = self.client.post(f'/api/v1/bookings/{booking_id}/add_guest/', data={'guest_id': foreign_guest.id}, format='json')
        self.assertEqual(resp.status_code, 400)


class PriceCoverageTests(APITestCase):
    """Единица должна явно продаваться (иметь UnitPrice) на весь период — иначе бронь 0₽ недопустима."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('pricer', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+1'
        }, format='json')
        return resp.data['id']

    def test_booking_rejected_when_no_price_at_all(self):
        guest_id = self._guest('g1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('не продаётся', str(resp.data))

    def test_booking_rejected_when_partially_priced(self):
        UnitPrice.objects.create(unit=self.unit, start_date='2026-08-01', end_date='2026-08-02', price=1000)
        guest_id = self._guest('g2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_booking_accepted_when_fully_covered_by_multiple_ranges(self):
        UnitPrice.objects.create(unit=self.unit, start_date='2026-08-01', end_date='2026-08-02', price=5000)
        UnitPrice.objects.create(unit=self.unit, start_date='2026-08-03', end_date='2026-08-04', price=6000)
        guest_id = self._guest('g3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(float(resp.data['total_price']), 22000.0)

    def test_direct_orm_creation_also_blocked_without_price(self):
        """Модельный clean() — страховка и для создания в обход API (ORM/admin/сид-скрипты)."""
        from django.core.exceptions import ValidationError
        from bookings.models import Booking

        guest = Guest.objects.create(
            created_by=self.user, first_name='X', last_name='Y', email='xy@test.local', phone='+1'
        )
        with self.assertRaises(ValidationError):
            Booking.objects.create(
                unit=self.unit, guest=guest, check_in='2026-08-01', check_out='2026-08-05', guests_count=1
            )


class ManualBookingTests(APITestCase):
    """Ручная бронь — цена своя, оплата мимо сервиса, опционально комиссия платформы."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('manual_booking_user', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _guest(self, email):
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+1'
        }, format='json')
        return resp.data['id']

    def test_manual_booking_without_price_coverage_succeeds_with_explicit_total_price(self):
        # Нет ни одной UnitPrice — обычная бронь была бы отклонена, ручная — нет.
        guest_id = self._guest('manual1@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '12345.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['total_price'], '12345.00')

    def test_manual_booking_without_total_price_rejected(self):
        guest_id = self._guest('manual2@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_manual_booking_charges_commission_when_enabled(self):
        from payments.models import PlatformCommission
        commission = PlatformCommission.objects.create(
            name='__test_manual_commission__', commission_percent=10, commission_fixed=0,
            is_active=True, apply_to_manual_bookings=True,
        )
        self.user.platform_commission = commission
        self.user.save()

        guest_id = self._guest('manual3@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '1000.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

        from payments.models import Payment
        payment = Payment.objects.filter(user=self.user, payment_type='manual').first()
        self.assertIsNotNone(payment)
        self.assertEqual(payment.amount, 1000)
        self.assertEqual(payment.commission, 100)  # 10% от 1000
        self.assertEqual(payment.amount_after_commission, 900)
        self.assertEqual(payment.applied_commission_id, commission.id)

        # Комиссия только зафиксирована для будущей сверки — баланс не трогаем.
        self.user.refresh_from_db()
        self.assertEqual(self.user.balance, 0)

    def test_manual_booking_no_commission_when_checkbox_disabled(self):
        from payments.models import PlatformCommission
        commission = PlatformCommission.objects.create(
            name='__test_manual_no_commission__', commission_percent=10, commission_fixed=0,
            is_active=True, apply_to_manual_bookings=False,
        )
        self.user.platform_commission = commission
        self.user.save()

        guest_id = self._guest('manual4@test.local')
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'guest_ids': [guest_id], 'is_manual': True,
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
            'total_price': '1000.00',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

        from payments.models import Payment
        self.assertFalse(Payment.objects.filter(user=self.user, payment_type='manual').exists())
