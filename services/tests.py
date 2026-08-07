from datetime import date

from rest_framework.test import APITestCase

from accounts.testing_utils import make_trial_tariff, create_active_user, make_rate_plan_with_price
from hotels.models import Hotel
from units.models import Unit, UnitCategory, UnitService, CategoryService
from bookings.models import Booking, Guest, BookingGuest, BookingService
from .models import Service
from .utils import (
    get_unit_services_breakdown, get_effective_unit_services,
    attach_included_and_free_services, attach_additional_services,
)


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

    def test_rate_plan_included_service_shown_even_without_unit_connection(self):
        """
        Услуга, добавленная в RatePlan.included_services, но не подключённая
        ни к юниту (UnitService), ни к его категории (CategoryService) —
        всё равно included: «включено в тариф» само по себе достаточное
        основание, отдельное подключение к юниту для этого не требуется
        (в отличие от optional-услуг, докупаемых отдельно).
        """
        other_service = Service.objects.create(user=self.owner, name='Unrelated', price=200)
        self.rate_plan.included_services.add(other_service)
        breakdown = get_unit_services_breakdown(self.unit, rate_plan=self.rate_plan)
        self.assertIn(other_service, breakdown['included'])
        self.assertNotIn(other_service, breakdown['optional'])


class CategoryServiceInheritanceTests(APITestCase):
    """get_effective_unit_services — объединение UnitService (юнит) и CategoryService (категория)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('category_service_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit = Unit.objects.create(hotel=self.hotel, category=self.category, name='R', adult_capacity=2)

        self.wifi = Service.objects.create(user=self.owner, name='Wi-Fi', price=0)
        self.breakfast = Service.objects.create(user=self.owner, name='Завтрак', price=500)
        self.transfer = Service.objects.create(user=self.owner, name='Трансфер', price=1500)

    def test_category_service_reaches_unit_without_its_own_unit_service(self):
        CategoryService.objects.create(category=self.category, service=self.wifi, is_available=True)
        breakdown = get_unit_services_breakdown(self.unit)
        self.assertIn(self.wifi, breakdown['included'])

        effective = get_effective_unit_services(self.unit)
        self.assertEqual(effective[self.wifi.id]['source'], 'category')

    def test_unit_without_category_ignores_category_services(self):
        standalone_unit = Unit.objects.create(hotel=self.hotel, name='Standalone', adult_capacity=2)
        CategoryService.objects.create(category=self.category, service=self.wifi, is_available=True)
        effective = get_effective_unit_services(standalone_unit)
        self.assertNotIn(self.wifi.id, effective)

    def test_unit_level_true_overrides_category_level_false(self):
        CategoryService.objects.create(category=self.category, service=self.breakfast, is_available=False)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=True)

        breakdown = get_unit_services_breakdown(self.unit)
        self.assertIn(self.breakfast, breakdown['optional'])
        effective = get_effective_unit_services(self.unit)
        self.assertTrue(effective[self.breakfast.id]['is_available'])
        self.assertEqual(effective[self.breakfast.id]['source'], 'unit')

    def test_unit_level_false_overrides_category_level_true(self):
        CategoryService.objects.create(category=self.category, service=self.breakfast, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=False)

        breakdown = get_unit_services_breakdown(self.unit)
        self.assertNotIn(self.breakfast, breakdown['optional'])
        self.assertNotIn(self.breakfast, breakdown['included'])
        effective = get_effective_unit_services(self.unit)
        self.assertFalse(effective[self.breakfast.id]['is_available'])
        self.assertEqual(effective[self.breakfast.id]['source'], 'unit')

    def test_union_of_category_and_unit_services_deduplicates_overlap(self):
        """
        Категория даёт wifi+завтрак, юнит отдельно даёт завтрак+трансфер —
        итог объединяется без дублей (завтрак упоминается на обоих уровнях
        с одинаковым is_available=True, побеждает запись юнита).
        """
        CategoryService.objects.create(category=self.category, service=self.wifi, is_available=True)
        CategoryService.objects.create(category=self.category, service=self.breakfast, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.transfer, is_available=True)

        breakdown = get_unit_services_breakdown(self.unit)
        self.assertIn(self.wifi, breakdown['included'])  # price=0
        self.assertIn(self.breakfast, breakdown['optional'])
        self.assertIn(self.transfer, breakdown['optional'])
        self.assertEqual(len(breakdown['optional']), 2)  # завтрак не задвоился

        effective = get_effective_unit_services(self.unit)
        self.assertEqual(len(effective), 3)
        self.assertEqual(effective[self.breakfast.id]['source'], 'unit')
        self.assertEqual(effective[self.wifi.id]['source'], 'category')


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

    def test_rate_plan_included_service_attached_even_without_unit_connection(self):
        """
        Баг из промпта фронта: услуга включена в тариф, но не подключена ни
        к юниту, ни к его категории — гость всё равно должен получить её
        бесплатно подключённой к брони, а не потерять её вовсе.
        """
        spa = Service.objects.create(user=self.owner, name='Спа', price=1000)
        self.rate_plan.included_services.add(spa)

        attach_included_and_free_services(self.booking)

        spa_bs = BookingService.objects.get(booking=self.booking, service=spa)
        self.assertEqual(spa_bs.price_at_booking, 0)
        self.assertEqual(spa_bs.quantity, 3)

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
