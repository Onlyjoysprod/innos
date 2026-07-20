from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user, make_rate_plan, add_rate_plan_period
from hotels.models import Hotel
from units.models import Unit
from bookings.models import Guest, Booking, BookingGuest
from bookings.utils import validate_occupancy
from widget.models import Widget


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class ValidateOccupancyTests(APITestCase):
    """
    bookings.utils.validate_occupancy — номер с 3 взрослыми и 1 детским
    местом: взрослое место универсальное (взрослый ИЛИ ребёнок), детское —
    только ребёнок. Значит "1 детское место" не значит "максимум 1 ребёнок":
    ребёнок может занять и свободное взрослое место.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('occupancy_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(
            hotel=self.hotel, name='Room', adult_capacity=3, child_capacity=1, is_active=True
        )

    def test_exact_fit_passes(self):
        validate_occupancy(self.unit, adults_count=3, children_count=1)  # 3+1 = ровно вместимость

    def test_two_children_using_spare_adult_slot_passes(self):
        # 1 детское место занято ребёнком, второй ребёнок — на свободном взрослом месте.
        validate_occupancy(self.unit, adults_count=2, children_count=2)

    def test_adults_cannot_overflow_into_child_only_slot(self):
        # 4 взрослых <= общая вместимость (4), но взрослых мест только 3 —
        # детское место взрослый занять не может.
        with self.assertRaises(DjangoValidationError):
            validate_occupancy(self.unit, adults_count=4, children_count=0)

    def test_total_exceeding_capacity_rejected(self):
        with self.assertRaises(DjangoValidationError):
            validate_occupancy(self.unit, adults_count=3, children_count=2)  # 5 > 4

    def test_children_alone_within_total_capacity_passes(self):
        validate_occupancy(self.unit, adults_count=0, children_count=4)  # все места заняты детьми — валидно


class BookingCapacityIntegrationTests(APITestCase):
    """Сквозные сценарии: владелец/виджет/add_guest/прямое создание через ORM (каналы)."""

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('occupancy_integration_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True,
            child_price_age_from=0, child_price_age_to=17,
        )
        self.unit = Unit.objects.create(
            hotel=self.hotel, name='Room', adult_capacity=3, child_capacity=1, is_active=True
        )
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)
        self.rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode='per_guest', use_child_pricing=True,
            available_booking_engine=True,
        )
        add_rate_plan_period(self.rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        self.widget = Widget.objects.create(user=self.owner, name='Widget')

    def _adult_guest(self, suffix=''):
        return Guest.objects.create(
            created_by=self.owner, first_name='A', last_name=f'B{suffix}',
            email=f'a{suffix}@test.local', phone='+79990000000',
        )

    def test_owner_booking_rejected_when_exceeds_total_capacity(self):
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(4)]  # 4 взрослых > adult_capacity=3
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 4,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_owner_booking_two_children_use_spare_adult_slot(self):
        guests = [
            {'guest_id': self._adult_guest('m').id},  # основной взрослый
            {'guest_id': self._adult_guest('2').id},  # второй взрослый
            {'child_age': 5},
            {'child_age': 7},  # второй ребёнок занимает свободное взрослое место
        ]
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 4,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_owner_booking_rejected_when_adults_alone_exceed_adult_capacity(self):
        # 4 взрослых, 0 детей — не помогает даже пустующее детское место.
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(4)]
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 4,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_widget_booking_rejected_over_capacity(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 5,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_widget_booking_within_capacity_passes(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 4,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
            'children': [3, 5],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_add_guest_rejected_when_would_exceed_capacity(self):
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(3)]  # заполняем все 3 взрослых места
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        create_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 3,
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)
        booking_id = create_resp.data['id']

        # Ещё 1 ребёнок — как раз на детское место (должно пройти).
        add_resp = self.client.post(f'/api/v1/bookings/{booking_id}/add_guest/', data={'child_age': 4})
        self.assertEqual(add_resp.status_code, 201, add_resp.data)

        # А вот ещё один взрослый гость сверху — уже некуда (3 взрослых + 1
        # ребёнок = вся вместимость 4 занята).
        extra_guest = self._adult_guest('extra')
        add_resp2 = self.client.post(
            f'/api/v1/bookings/{booking_id}/add_guest/', data={'guest_id': extra_guest.id}
        )
        self.assertEqual(add_resp2.status_code, 400)

    def test_direct_orm_creation_rejects_over_capacity_booking(self):
        # Имитация канальной (source=channel) брони — только guests_count,
        # без детального списка гостей; грубая проверка в Booking.clean().
        with self.assertRaises(DjangoValidationError):
            Booking.objects.create(
                unit=self.unit, rate_plan=self.rate_plan, check_in=self.check_in, check_out=self.check_out,
                guests_count=5, source='channel',
            )

    def test_direct_orm_creation_within_capacity_succeeds(self):
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, check_in=self.check_in, check_out=self.check_out,
            guests_count=4, source='channel',
        )
        self.assertIsNotNone(booking.id)
