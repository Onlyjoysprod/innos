from datetime import date, timedelta

from django.core.exceptions import ValidationError
from rest_framework.test import APITestCase

from accounts.testing_utils import make_trial_tariff, create_active_user
from hotels.models import Hotel
from units.models import Unit
from .models import RatePlan, RatePlanUnit, RatePlanPeriod, RatePlanCancellationPeriod


class RatePlanPriceTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('rateplan_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', capacity=2)
        self.start = date(2026, 8, 1)
        self.end = date(2026, 8, 5)

    def _standard_plan(self, price=1000):
        plan = RatePlan.objects.create(owner=self.owner, name='Стандартный', price_mode='manual')
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(rate_plan_unit=rpu, start_date=self.start, end_date=self.end, price=price)
        return plan

    def test_manual_price_returned_for_covered_date(self):
        plan = self._standard_plan(price=1000)
        self.assertEqual(plan.get_price_for_unit_date(self.unit, self.start), 1000)

    def test_manual_price_none_outside_period(self):
        plan = self._standard_plan(price=1000)
        self.assertIsNone(plan.get_price_for_unit_date(self.unit, self.end + timedelta(days=1)))

    def test_sales_closed_makes_price_none(self):
        plan = RatePlan.objects.create(owner=self.owner, name='Закрытый', price_mode='manual')
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=self.start, end_date=self.end, price=1000, sales_closed=True
        )
        self.assertIsNone(plan.get_price_for_unit_date(self.unit, self.start))

    def test_derived_plan_applies_discount_and_rounding(self):
        standard = self._standard_plan(price=1000)
        derived = RatePlan.objects.create(
            owner=self.owner, name='Со скидкой', price_mode='derived',
            derived_from=standard, price_adjustment_percent=15, price_rounding='10',
        )
        # 1000 * (1 - 0.15) = 850 — уже кратно 10, округление не меняет
        self.assertEqual(derived.get_price_for_unit_date(self.unit, self.start), 850)

    def test_derived_plan_markup_with_rounding_to_100(self):
        standard = self._standard_plan(price=1050)
        derived = RatePlan.objects.create(
            owner=self.owner, name='С наценкой', price_mode='derived',
            derived_from=standard, price_adjustment_percent=-10, price_rounding='100',
        )
        # 1050 * 1.10 = 1155 -> округление до 100 -> 1200
        self.assertEqual(derived.get_price_for_unit_date(self.unit, self.start), 1200)

    def test_derived_plan_returns_none_when_source_has_no_price(self):
        standard = self._standard_plan(price=1000)
        derived = RatePlan.objects.create(
            owner=self.owner, name='Со скидкой', price_mode='derived',
            derived_from=standard, price_adjustment_percent=10,
        )
        self.assertIsNone(derived.get_price_for_unit_date(self.unit, self.end + timedelta(days=1)))

    def test_self_reference_cycle_rejected(self):
        plan = RatePlan.objects.create(owner=self.owner, name='Loop', price_mode='derived')
        plan.derived_from = plan
        with self.assertRaises(ValidationError):
            plan.save()

    def test_two_plan_cycle_rejected(self):
        a = RatePlan.objects.create(owner=self.owner, name='A', price_mode='derived')
        b = RatePlan.objects.create(owner=self.owner, name='B', price_mode='derived', derived_from=a)
        a.derived_from = b
        with self.assertRaises(ValidationError):
            a.save()


class MinNightsInheritanceTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('minnights_owner', tariff=self.trial)

    def test_manual_min_nights_returned_directly(self):
        plan = RatePlan.objects.create(owner=self.owner, name='P', min_nights_mode='manual', min_nights=3)
        self.assertEqual(plan.get_effective_min_nights(), 3)

    def test_inherited_min_nights_follows_source(self):
        source = RatePlan.objects.create(owner=self.owner, name='Source', min_nights=2)
        dependent = RatePlan.objects.create(
            owner=self.owner, name='Dependent', min_nights_mode='inherited', min_nights_source=source
        )
        self.assertEqual(dependent.get_effective_min_nights(), 2)

        source.min_nights = 5
        source.save()
        self.assertEqual(dependent.get_effective_min_nights(), 5)


class EligibleRatePlansTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('eligible_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', capacity=2)
        self.start = date(2026, 8, 1)
        self.end = date(2026, 8, 5)

    def _plan(self, **kwargs):
        defaults = dict(owner=self.owner, name='Plan', price_mode='manual')
        defaults.update(kwargs)
        plan = RatePlan.objects.create(**defaults)
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(rate_plan_unit=rpu, start_date=self.start, end_date=self.end, price=1000)
        return plan

    def test_eligible_by_channel_flag(self):
        from bookings.utils import get_eligible_rate_plans
        front_desk_only = self._plan(name='FrontDesk', available_front_desk=True, available_booking_engine=False)
        self._plan(name='OtaOnly', available_front_desk=False, available_ota=True)

        front_desk_eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='front_desk')
        self.assertIn(front_desk_only, front_desk_eligible)

        engine_eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(front_desk_only, engine_eligible)

    def test_checkin_closed_excludes_plan(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(name='ClosedArrival', available_booking_engine=True)
        rpu = RatePlanUnit.objects.get(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.filter(rate_plan_unit=rpu).update(checkin_closed=True)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_min_nights_excludes_plan_when_stay_too_short(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(name='LongStayOnly', available_booking_engine=True, min_nights=10)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_gap_in_price_excludes_plan(self):
        from bookings.utils import get_eligible_rate_plans
        plan = RatePlan.objects.create(
            owner=self.owner, name='Partial', price_mode='manual', available_booking_engine=True
        )
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=self.start, end_date=self.start + timedelta(days=1), price=1000
        )
        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_release_window_excludes_plan_too_far_in_advance(self):
        from bookings.utils import get_eligible_rate_plans
        # Открывается только за 1 день до заезда — сейчас до self.start (в
        # будущем) гораздо больше суток, значит ещё не открыт.
        plan = self._plan(name='LastMinuteOnly', available_booking_engine=True, release_open_days_before=1)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_release_window_excludes_plan_too_close_to_arrival(self):
        from bookings.utils import get_eligible_rate_plans
        near_check_in = date.today() + timedelta(days=1)
        near_check_out = near_check_in + timedelta(days=2)
        plan = RatePlan.objects.create(
            owner=self.owner, name='AdvancePurchaseOnly', price_mode='manual',
            available_booking_engine=True, release_close_days_before=30,
        )
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=near_check_in, end_date=near_check_out, price=1000
        )

        eligible = get_eligible_rate_plans(self.unit, near_check_in, near_check_out, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_release_window_default_zero_means_always_open(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(name='AlwaysOpen', available_booking_engine=True)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertIn(plan, eligible)


class CancellationPolicyTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('cancellation_owner', tariff=self.trial)

    def test_base_free_cancellation_days_used_by_default(self):
        plan = RatePlan.objects.create(owner=self.owner, name='P', free_cancellation_days_before=5)
        self.assertEqual(plan.get_free_cancellation_days_before(date(2026, 8, 1)), 5)

    def test_period_override_wins_for_covered_dates(self):
        plan = RatePlan.objects.create(owner=self.owner, name='P', free_cancellation_days_before=5)
        RatePlanCancellationPeriod.objects.create(
            rate_plan=plan, start_date=date(2026, 12, 20), end_date=date(2027, 1, 10),
            free_cancellation_days_before=14,
        )
        self.assertEqual(plan.get_free_cancellation_days_before(date(2026, 12, 25)), 14)
        self.assertEqual(plan.get_free_cancellation_days_before(date(2026, 8, 1)), 5)
