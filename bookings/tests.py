from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user
from hotels.models import Hotel
from units.models import Unit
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
