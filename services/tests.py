from datetime import date

from rest_framework.test import APITestCase

from accounts.testing_utils import make_trial_tariff, create_active_user, make_rate_plan_with_price
from hotels.models import Hotel
from units.models import Unit, UnitService
from bookings.models import Booking, Guest, BookingGuest, BookingService
from .models import Service
from .utils import get_unit_services_breakdown, attach_included_and_free_services, attach_additional_services


class ServicesBreakdownTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('services_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

        self.wifi = Service.objects.create(user=self.owner, name='Wi-Fi', price=0)
        self.breakfast = Service.objects.create(user=self.owner, name='Завтрак', price=500)
        self.spa = Service.objects.create(user=self.owner, name='Спа', price=1000)
        UnitService.objects.create(unit=self.unit, service=self.wifi, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.spa, is_available=True)

        self.rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, date(2026, 8, 1), date(2026, 8, 5), 1000
        )

    def test_free_service_always_included_without_rate_plan(self):
        breakdown = get_unit_services_breakdown(self.unit, rate_plan=None)
        self.assertIn(self.wifi, breakdown['included'])
        self.assertIn(self.breakfast, breakdown['optional'])
        self.assertIn(self.spa, breakdown['optional'])

    def test_service_in_rate_plan_becomes_included(self):
        self.rate_plan.included_services.add(self.breakfast)
        breakdown = get_unit_services_breakdown(self.unit, rate_plan=self.rate_plan)
        self.assertIn(self.wifi, breakdown['included'])
        self.assertIn(self.breakfast, breakdown['included'])
        self.assertIn(self.spa, breakdown['optional'])

    def test_service_not_connected_to_unit_is_ignored(self):
        other_service = Service.objects.create(user=self.owner, name='Unrelated', price=200)
        self.rate_plan.included_services.add(other_service)
        breakdown = get_unit_services_breakdown(self.unit, rate_plan=self.rate_plan)
        self.assertNotIn(other_service, breakdown['included'])
        self.assertNotIn(other_service, breakdown['optional'])


class AttachServicesToBookingTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('attach_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

        self.wifi = Service.objects.create(user=self.owner, name='Wi-Fi', price=0)
        self.breakfast = Service.objects.create(user=self.owner, name='Завтрак', price=500)
        UnitService.objects.create(unit=self.unit, service=self.wifi, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=True)

        self.check_in, self.check_out = date(2026, 8, 1), date(2026, 8, 4)  # 3 ночи
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, self.check_in, self.check_out, 1000)
        self.rate_plan.included_services.add(self.breakfast)

        guest = Guest.objects.create(created_by=self.owner, first_name='A', last_name='B', email='a@test.local', phone='+79990000000')
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan,
            check_in=self.check_in, check_out=self.check_out, guests_count=1,
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)

    def test_included_and_free_services_attached_with_zero_price(self):
        attach_included_and_free_services(self.booking)
        wifi_bs = BookingService.objects.get(booking=self.booking, service=self.wifi)
        breakfast_bs = BookingService.objects.get(booking=self.booking, service=self.breakfast)
        self.assertEqual(wifi_bs.price_at_booking, 0)
        self.assertEqual(breakfast_bs.price_at_booking, 0)
        self.assertEqual(wifi_bs.quantity, 3)

    def test_additional_service_multiplies_by_nights_and_increases_total_price(self):
        spa = Service.objects.create(user=self.owner, name='Спа', price=500)
        UnitService.objects.create(unit=self.unit, service=spa, is_available=True)
        original_total = self.booking.total_price

        attach_additional_services(self.booking, [spa])

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.total_price, original_total + 500 * 3)
        bs = BookingService.objects.get(booking=self.booking, service=spa)
        self.assertEqual(bs.quantity, 3)
        self.assertEqual(bs.price_at_booking, 500)

    def test_additional_service_already_attached_is_not_duplicated(self):
        attach_included_and_free_services(self.booking)  # добавит breakfast как included
        original_total = self.booking.total_price

        attach_additional_services(self.booking, [self.breakfast])

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.total_price, original_total)
        self.assertEqual(BookingService.objects.filter(booking=self.booking, service=self.breakfast).count(), 1)
