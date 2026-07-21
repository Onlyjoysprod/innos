from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import (
    make_trial_tariff, create_active_user, create_manager_user, make_rate_plan, add_rate_plan_period,
)
from core.utils import validate_child_age_settings
from hotels.models import Hotel
from units.models import Unit, UnitCategory
from bookings.models import Guest, Booking, BookingGuest
from bookings.utils import (
    get_effective_child_settings, get_max_child_age, get_child_nightly_price, calculate_children_surcharge,
)
from widget.models import Widget


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class ChildAgeSettingsValidationTests(APITestCase):
    """core.utils.validate_child_age_settings — общая валидация на всех 4 уровнях."""

    def test_both_none_skips_validation(self):
        validate_child_age_settings(None, None)  # уровень не настроен — наследуется дальше

    def test_both_or_neither(self):
        with self.assertRaises(DjangoValidationError):
            validate_child_age_settings(5, None)
        with self.assertRaises(DjangoValidationError):
            validate_child_age_settings(None, 12)

    def test_age_from_must_be_lte_age_to(self):
        with self.assertRaises(DjangoValidationError):
            validate_child_age_settings(12, 5)

    def test_valid_settings_pass(self):
        validate_child_age_settings(3, 12)
        validate_child_age_settings(0, 12)  # без бесплатного тарифа — детская цена с рождения


class ChildSettingsInheritanceTests(APITestCase):
    """get_effective_child_settings — цепочка Unit -> UnitCategory -> Hotel -> User."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('child_chain_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True
        )
        self.category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit = Unit.objects.create(hotel=self.hotel, category=self.category, name='Room', is_active=True)

    def test_returns_default_when_nothing_configured(self):
        from core.constants import DEFAULT_MAX_CHILD_AGE
        self.assertEqual(get_effective_child_settings(self.unit), (None, None))
        self.assertEqual(get_max_child_age(self.unit), DEFAULT_MAX_CHILD_AGE)

    def test_falls_back_to_owner(self):
        self.owner.child_price_age_from = 0
        self.owner.child_price_age_to = 5
        self.owner.save()
        self.assertEqual(get_effective_child_settings(self.unit), (0, 5))
        self.assertEqual(get_max_child_age(self.unit), 5)

    def test_hotel_overrides_owner(self):
        self.owner.child_price_age_from = 0
        self.owner.child_price_age_to = 5
        self.owner.save()
        self.hotel.child_price_age_from = 4
        self.hotel.child_price_age_to = 12
        self.hotel.save()
        self.assertEqual(get_effective_child_settings(self.unit), (4, 12))
        self.assertEqual(get_max_child_age(self.unit), 12)

    def test_category_overrides_hotel(self):
        self.hotel.child_price_age_from = 3
        self.hotel.child_price_age_to = 10
        self.hotel.save()
        self.category.child_price_age_from = 5
        self.category.child_price_age_to = 14
        self.category.save()
        self.assertEqual(get_effective_child_settings(self.unit), (5, 14))

    def test_unit_overrides_category(self):
        self.category.child_price_age_from = 5
        self.category.child_price_age_to = 14
        self.category.save()
        self.unit.child_price_age_from = 1
        self.unit.child_price_age_to = 8
        self.unit.save()
        self.assertEqual(get_effective_child_settings(self.unit), (1, 8))

    def test_explicit_from_zero_stops_chain_and_means_no_free_tier(self):
        # Владелец настроил детскую цену 3-10 (0-2 бесплатно), но отель явно
        # отключил бесплатное размещение (age_from=0) со своим диапазоном —
        # у отеля цепочка останавливается целиком, настройка владельца не наследуется.
        self.owner.child_price_age_from = 3
        self.owner.child_price_age_to = 10
        self.owner.save()
        self.hotel.child_price_age_from = 0
        self.hotel.child_price_age_to = 12
        self.hotel.save()
        self.assertEqual(get_effective_child_settings(self.unit), (0, 12))

    def test_other_hotel_of_same_owner_unaffected_by_this_hotel_override(self):
        other_hotel = Hotel.objects.create(
            user=self.owner, name='H2', address='A', city='C', country='C', is_active=True
        )
        other_unit = Unit.objects.create(hotel=other_hotel, name='Room2', is_active=True)
        self.owner.child_price_age_from = 0
        self.owner.child_price_age_to = 5
        self.owner.save()
        self.hotel.child_price_age_from = 3
        self.hotel.child_price_age_to = 12
        self.hotel.save()
        self.assertEqual(get_effective_child_settings(self.unit), (3, 12))
        self.assertEqual(get_effective_child_settings(other_unit), (0, 5))

    def test_standalone_unit_falls_back_directly_to_owner(self):
        standalone = Unit.objects.create(owner=self.owner, name='Standalone', is_active=True)
        self.owner.child_price_age_from = 4
        self.owner.child_price_age_to = 15
        self.owner.save()
        self.assertEqual(get_effective_child_settings(standalone), (4, 15))


class ChildPricingCalculationTests(APITestCase):
    """get_child_nightly_price / calculate_children_surcharge."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('child_calc_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True,
            child_price_age_from=3, child_price_age_to=10,  # 0-2 бесплатно (неявно), 3-10 по детской цене
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', is_active=True)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)
        self.rate_plan = make_rate_plan(self.owner, self.unit, pricing_mode='per_guest', use_child_pricing=True)
        add_rate_plan_period(
            self.rate_plan, self.unit, self.check_in, self.check_out, price=1000, child_price=300,
        )

    def test_free_age_returns_zero(self):
        price = get_child_nightly_price(self.rate_plan, self.unit, self.check_in, age=1)
        self.assertEqual(price, Decimal('0'))

    def test_discount_age_uses_child_price(self):
        price = get_child_nightly_price(self.rate_plan, self.unit, self.check_in, age=5)
        self.assertEqual(price, Decimal('300'))

    def test_discount_age_without_child_price_falls_back_to_adult(self):
        later_check_in = self.check_out + timedelta(days=5)
        later_check_out = later_check_in + timedelta(days=1)
        add_rate_plan_period(self.rate_plan, self.unit, later_check_in, later_check_out, price=1200)
        price = get_child_nightly_price(self.rate_plan, self.unit, later_check_in, age=5)
        self.assertEqual(price, Decimal('1200'))

    def test_age_outside_bands_charged_as_adult(self):
        price = get_child_nightly_price(self.rate_plan, self.unit, self.check_in, age=15)
        self.assertEqual(price, Decimal('1000'))

    def test_calculate_children_surcharge_sums_multiple_children(self):
        # 2 ночи; ребёнок 1 год (бесплатно) + ребёнок 5 лет (300/ночь) + взрослый по возрасту 15 (1000/ночь)
        surcharge = calculate_children_surcharge(
            self.rate_plan, self.unit, self.check_in, self.check_out, [1, 5, 15]
        )
        self.assertEqual(surcharge, Decimal('0') + Decimal('600') + Decimal('2000'))

    def test_child_priced_as_full_adult_when_use_child_pricing_disabled(self):
        """use_child_pricing управляет только ценой — без него ребёнок как обычный гость, полной ценой."""
        self.rate_plan.use_child_pricing = False
        self.rate_plan.save()
        surcharge = calculate_children_surcharge(
            self.rate_plan, self.unit, self.check_in, self.check_out, [5]
        )
        self.assertEqual(surcharge, Decimal('2000'))  # 2 ночи * 1000 (как у взрослого)

    def test_surcharge_zero_without_children(self):
        surcharge = calculate_children_surcharge(self.rate_plan, self.unit, self.check_in, self.check_out, [])
        self.assertEqual(surcharge, Decimal('0'))


class BookingGuestChildValidationTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('booking_guest_child_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True,
            child_price_age_from=3, child_price_age_to=10,  # 0-2 бесплатно (неявно), 3-10 по детской цене
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', is_active=True)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)
        self.guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )

    def _make_booking(self, use_child_pricing):
        pricing_mode = 'per_guest' if use_child_pricing else 'per_unit'
        rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode=pricing_mode, use_child_pricing=use_child_pricing
        )
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        return Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=self.check_in, check_out=self.check_out,
        )

    def test_requires_guest_or_child_age(self):
        booking = self._make_booking(use_child_pricing=True)
        bg = BookingGuest(booking=booking)
        with self.assertRaises(DjangoValidationError):
            bg.save()

    def test_main_guest_cannot_be_child(self):
        booking = self._make_booking(use_child_pricing=True)
        bg = BookingGuest(booking=booking, is_main=True, child_age=5)
        with self.assertRaises(DjangoValidationError):
            bg.save()

    def test_main_guest_requires_guest_id(self):
        booking = self._make_booking(use_child_pricing=True)
        bg = BookingGuest(booking=booking, is_main=True)
        with self.assertRaises(DjangoValidationError):
            bg.save()

    def test_child_age_accepted_without_use_child_pricing(self):
        """use_child_pricing не гейтит саму возможность зарегистрировать ребёнка — только цену."""
        booking = self._make_booking(use_child_pricing=False)
        bg = BookingGuest(booking=booking, child_age=5)
        bg.save()
        self.assertIsNone(bg.guest_id)
        self.assertEqual(bg.child_age, 5)

    def test_child_age_rejected_beyond_max_child_age(self):
        booking = self._make_booking(use_child_pricing=True)
        bg = BookingGuest(booking=booking, child_age=11)  # max_child_age у этого отеля = 10
        with self.assertRaises(DjangoValidationError):
            bg.save()

    def test_valid_child_guest_saves(self):
        booking = self._make_booking(use_child_pricing=True)
        bg = BookingGuest(booking=booking, child_age=5)
        bg.save()
        self.assertIsNone(bg.guest_id)
        self.assertEqual(bg.child_age, 5)


class BookingChildPricingIntegrationTests(APITestCase):
    """Сквозные сценарии через API: owner-side и widget-side создание брони с детьми."""

    def setUp(self):
        cache.clear()  # см. widget/tests.py — сброс общего LocMemCache-счётчика WidgetBookingThrottle
        self.trial = make_trial_tariff()
        self.owner = create_active_user('child_integration_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True,
            child_price_age_from=3, child_price_age_to=10,  # 0-2 бесплатно (неявно), 3-10 по детской цене
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=4, is_active=True)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)  # 2 ночи
        self.rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode='per_guest', use_child_pricing=True,
            available_booking_engine=True,
        )
        add_rate_plan_period(
            self.rate_plan, self.unit, self.check_in, self.check_out, price=1000, child_price=300,
        )
        self.widget = Widget.objects.create(user=self.owner, name='Widget')

    def test_owner_creates_booking_with_child_guest(self):
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': adult.id}, {'child_age': 5}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 2 ночи * 1000 (комната) + 2 ночи * 300 (ребёнок 5 лет) = 2600
        self.assertEqual(float(resp.data['total_price']), 2600.0)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.booking_guests.filter(child_age=5).count(), 1)

    def test_owner_booking_accepts_child_even_when_tariff_does_not_support_child_pricing(self):
        """use_child_pricing=False — ребёнок принимается, но тарифицируется как обычный взрослый гость."""
        self.rate_plan.use_child_pricing = False
        self.rate_plan.save()
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': adult.id}, {'child_age': 5}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 2 ночи * 1000 (взрослый) + 2 ночи * 1000 (ребёнок как взрослый, use_child_pricing=False) = 4000
        self.assertEqual(float(resp.data['total_price']), 4000.0)

    def test_widget_creates_booking_with_children(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 3,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
            'children': [1, 5],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 2 ночи * 1000 + (1 год бесплатно) + 2 ночи * 300 (5 лет) = 2600
        self.assertEqual(float(resp.data['total_price']), 2600.0)
        booking = Booking.objects.get(id=resp.data['id'])
        self.assertEqual(booking.booking_guests.count(), 3)  # основной + 2 ребёнка
        self.assertEqual(set(booking.booking_guests.exclude(child_age=None).values_list('child_age', flat=True)), {1, 5})

    def test_widget_accepts_children_even_when_tariff_does_not_support_child_pricing(self):
        self.rate_plan.use_child_pricing = False
        self.rate_plan.save()
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
            'children': [5],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 2 ночи * 1000 (взрослый) + 2 ночи * 1000 (ребёнок как взрослый, use_child_pricing=False) = 4000
        self.assertEqual(float(resp.data['total_price']), 4000.0)

    def test_widget_rejects_child_age_beyond_max(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
            'children': [11],
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_add_guest_child_increases_total_price(self):
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        create_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': adult.id}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 1,
        }, format='json')
        booking_id = create_resp.data['id']
        base_total = float(create_resp.data['total_price'])
        self.assertEqual(base_total, 2000.0)

        add_resp = self.client.post(f'/api/v1/bookings/{booking_id}/add_guest/', data={'child_age': 5})
        self.assertEqual(add_resp.status_code, 201, add_resp.data)

        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(float(booking.total_price), base_total + 600.0)

    def test_remove_guest_child_decreases_total_price(self):
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        create_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id,
            'guests': [{'guest_id': adult.id}, {'child_age': 5}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
        }, format='json')
        booking_id = create_resp.data['id']
        with_child_total = float(create_resp.data['total_price'])
        self.assertEqual(with_child_total, 2600.0)

        child_bg = BookingGuest.objects.get(booking_id=booking_id, child_age=5)
        remove_resp = self.client.post(
            f'/api/v1/bookings/{booking_id}/remove_guest/', data={'booking_guest_id': child_bg.id}
        )
        self.assertEqual(remove_resp.status_code, 204, remove_resp.data)

        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(float(booking.total_price), 2000.0)


class PricingModeCalculationTests(APITestCase):
    """
    bookings.utils.calculate_price_for_period — pricing_mode='per_unit' игнорирует
    состав гостей (цена за номер целиком), pricing_mode='per_guest' умножает
    цену периода на adults_count (цена за 1 взрослого).
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('pricing_mode_calc_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=4, is_active=True)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)  # 2 ночи

    def test_per_unit_ignores_adults_count(self):
        from bookings.utils import calculate_price_for_period
        rate_plan = make_rate_plan(self.owner, self.unit, pricing_mode='per_unit')
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        price_1 = calculate_price_for_period(rate_plan, self.unit, self.check_in, self.check_out, adults_count=1)
        price_4 = calculate_price_for_period(rate_plan, self.unit, self.check_in, self.check_out, adults_count=4)
        self.assertEqual(price_1, Decimal('2000'))
        self.assertEqual(price_4, Decimal('2000'))  # цена номера не зависит от кол-ва гостей

    def test_per_guest_multiplies_by_adults_count(self):
        from bookings.utils import calculate_price_for_period
        rate_plan = make_rate_plan(self.owner, self.unit, pricing_mode='per_guest')
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        price_1 = calculate_price_for_period(rate_plan, self.unit, self.check_in, self.check_out, adults_count=1)
        price_3 = calculate_price_for_period(rate_plan, self.unit, self.check_in, self.check_out, adults_count=3)
        self.assertEqual(price_1, Decimal('2000'))
        self.assertEqual(price_3, Decimal('6000'))

    def test_add_remove_adult_guest_changes_total_price_in_per_guest_mode(self):
        rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode='per_guest', available_front_desk=True,
        )
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        create_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': adult.id}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 1,
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)
        booking_id = create_resp.data['id']
        self.assertEqual(float(create_resp.data['total_price']), 2000.0)

        extra_adult = Guest.objects.create(
            created_by=self.owner, first_name='C', last_name='D', email='c@test.local', phone='+2'
        )
        add_resp = self.client.post(
            f'/api/v1/bookings/{booking_id}/add_guest/', data={'guest_id': extra_adult.id}
        )
        self.assertEqual(add_resp.status_code, 201, add_resp.data)
        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(float(booking.total_price), 4000.0)  # +1 взрослый * 1000 * 2 ночи

        remove_resp = self.client.post(
            f'/api/v1/bookings/{booking_id}/remove_guest/', data={'guest_id': extra_adult.id}
        )
        self.assertEqual(remove_resp.status_code, 204, remove_resp.data)
        booking.refresh_from_db()
        self.assertEqual(float(booking.total_price), 2000.0)

    def test_add_adult_guest_does_not_change_total_price_in_per_unit_mode(self):
        rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode='per_unit', available_front_desk=True,
        )
        add_rate_plan_period(rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        adult = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000'
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        create_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': adult.id}],
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 1,
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)
        booking_id = create_resp.data['id']
        self.assertEqual(float(create_resp.data['total_price']), 2000.0)

        extra_adult = Guest.objects.create(
            created_by=self.owner, first_name='C', last_name='D', email='c@test.local', phone='+2'
        )
        add_resp = self.client.post(
            f'/api/v1/bookings/{booking_id}/add_guest/', data={'guest_id': extra_adult.id}
        )
        self.assertEqual(add_resp.status_code, 201, add_resp.data)
        booking = Booking.objects.get(id=booking_id)
        self.assertEqual(float(booking.total_price), 2000.0)  # цена номера не меняется от кол-ва гостей


class RatePlanGuestsCountRestrictionTests(APITestCase):
    """RatePlan.min_guests/max_guests — тариф применим только при подходящем guests_count."""

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guests_restriction_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=6, is_active=True)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)
        self.rate_plan = make_rate_plan(
            self.owner, self.unit, pricing_mode='per_guest', min_guests=3, max_guests=6,
            available_front_desk=True, available_booking_engine=True,
        )
        add_rate_plan_period(self.rate_plan, self.unit, self.check_in, self.check_out, price=1000)
        self.widget = Widget.objects.create(user=self.owner, name='Widget')

    def _adult_guest(self, suffix):
        return Guest.objects.create(
            created_by=self.owner, first_name='A', last_name=f'B{suffix}',
            email=f'a{suffix}@test.local', phone='+79990000000',
        )

    def test_owner_booking_rejected_when_too_few_guests(self):
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(2)]
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_owner_booking_accepted_within_guests_range(self):
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(3)]
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 3,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_owner_booking_rejected_when_too_many_guests(self):
        guests = [{'guest_id': self._adult_guest(i).id} for i in range(7)]
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': guests,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 7,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_widget_does_not_pick_plan_when_guests_count_too_low(self):
        # Единственный подключённый тариф требует от 3 гостей — при двух
        # гостях виджет не найдёт подходящий тариф вовсе.
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 2,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_widget_picks_plan_when_guests_count_fits(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in), 'check_out': str(self.check_out), 'guests_count': 4,
            'first_name': 'Ivan', 'last_name': 'Petrov', 'email': 'guest@test.local', 'phone': '+79990000000',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        # 4 взрослых * 1000 * 2 ночи
        self.assertEqual(float(resp.data['total_price']), 8000.0)


class GuestDocumentFieldsTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guest_doc_owner', tariff=self.trial)

    def test_guest_serializer_accepts_document_fields(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a@test.local', 'phone': '+79990000000',
            'document_type': 'birth_certificate', 'document_number': '123456',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['document_type'], 'birth_certificate')
        self.assertEqual(resp.data['document_number'], '123456')
        self.assertNotIn('passport_number', resp.data)

    def test_document_type_and_number_both_required_together(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'a@test.local', 'phone': '+79990000000',
            'document_type': 'passport',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_guest_model_clean_rejects_mismatched_document_fields(self):
        guest = Guest(
            created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000',
            document_number='123456',
        )
        with self.assertRaises(DjangoValidationError):
            guest.clean()
