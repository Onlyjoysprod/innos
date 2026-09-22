from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user, make_tariff
from hotels.models import Hotel
from units.models import Unit
from .models import (
    RatePlan, RatePlanUnit, RatePlanPeriod, RatePlanRestriction, RatePlanCancellationPeriod,
    set_restriction, set_price_period,
)


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class RatePlanPriceTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('rateplan_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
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

    def test_sales_closed_does_not_affect_price_but_blocks_availability(self):
        """
        Цена (RatePlanPeriod) и запрет на бронь (RatePlanRestriction) —
        независимые диапазоны: sales_closed больше не обнуляет цену, а
        отдельно проверяется через is_sales_closed/find_unavailable_dates.
        """
        from bookings.utils import is_sales_closed, find_unavailable_dates
        plan = RatePlan.objects.create(owner=self.owner, name='Закрытый', price_mode='manual')
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(rate_plan_unit=rpu, start_date=self.start, end_date=self.end, price=1000)
        set_restriction(rpu, self.start, self.end, sales_closed=True)

        self.assertEqual(plan.get_price_for_unit_date(self.unit, self.start), 1000)
        self.assertTrue(is_sales_closed(plan, self.unit, self.start))
        self.assertIn(self.start, find_unavailable_dates(plan, self.unit, self.start, self.end))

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


class PricingModeValidationTests(APITestCase):
    """RatePlan.pricing_mode ('per_unit' — цена за номер, 'per_guest' — цена за 1 человека) и его связь с use_child_pricing."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('pricing_mode_owner', tariff=self.trial)

    def test_use_child_pricing_rejected_on_per_unit_plan(self):
        with self.assertRaises(ValidationError):
            RatePlan.objects.create(
                owner=self.owner, name='Test', pricing_mode='per_unit', use_child_pricing=True,
            )

    def test_use_child_pricing_allowed_on_per_guest_plan(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='Test', pricing_mode='per_guest', use_child_pricing=True,
        )
        self.assertTrue(plan.use_child_pricing)

    def test_default_pricing_mode_is_per_unit(self):
        plan = RatePlan.objects.create(owner=self.owner, name='Test')
        self.assertEqual(plan.pricing_mode, 'per_unit')

    def test_min_guests_above_default_rejected_on_per_unit_plan(self):
        with self.assertRaises(ValidationError):
            RatePlan.objects.create(owner=self.owner, name='Test', pricing_mode='per_unit', min_guests=3)

    def test_max_guests_rejected_on_per_unit_plan(self):
        with self.assertRaises(ValidationError):
            RatePlan.objects.create(owner=self.owner, name='Test', pricing_mode='per_unit', max_guests=4)

    def test_guests_range_allowed_on_per_guest_plan(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='Test', pricing_mode='per_guest', min_guests=3, max_guests=6,
        )
        self.assertEqual(plan.min_guests, 3)
        self.assertEqual(plan.max_guests, 6)

    def test_max_guests_below_min_guests_rejected(self):
        with self.assertRaises(ValidationError):
            RatePlan.objects.create(
                owner=self.owner, name='Test', pricing_mode='per_guest', min_guests=5, max_guests=3,
            )

    def test_accepts_guests_count(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='Test', pricing_mode='per_guest', min_guests=3, max_guests=6,
        )
        self.assertFalse(plan.accepts_guests_count(2))
        self.assertTrue(plan.accepts_guests_count(3))
        self.assertTrue(plan.accepts_guests_count(6))
        self.assertFalse(plan.accepts_guests_count(7))

    def test_accepts_guests_count_no_upper_bound(self):
        plan = RatePlan.objects.create(owner=self.owner, name='Test', pricing_mode='per_guest', min_guests=3)
        self.assertFalse(plan.accepts_guests_count(2))
        self.assertTrue(plan.accepts_guests_count(100))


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
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        # Относительно date.today(), а не фиксированная дата: заезд должен
        # оставаться в будущем, иначе test_release_window_excludes_plan_too_far_in_advance
        # (окно продаж сравнивает timezone.now() с датой заезда, см.
        # RatePlan.is_release_open в rateplans/models.py) начинает считать
        # тариф уже открытым, как только сегодняшняя дата обгонит self.start.
        self.start = date.today() + timedelta(days=30)
        self.end = self.start + timedelta(days=4)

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
        set_restriction(rpu, self.start, self.end, checkin_closed=True)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_min_nights_excludes_plan_when_stay_too_short(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(name='LongStayOnly', available_booking_engine=True, min_nights=10)

        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertNotIn(plan, eligible)

    def test_guests_count_outside_range_excludes_plan(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(
            name='GroupOnly', available_booking_engine=True, pricing_mode='per_guest',
            min_guests=3, max_guests=6,
        )
        default_plan = self._plan(name='Regular', available_booking_engine=True)

        too_few = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine', guests_count=2)
        self.assertNotIn(plan, too_few)
        self.assertIn(default_plan, too_few)

        in_range = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine', guests_count=4)
        self.assertIn(plan, in_range)

        too_many = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine', guests_count=7)
        self.assertNotIn(plan, too_many)

    def test_guests_count_none_does_not_filter(self):
        from bookings.utils import get_eligible_rate_plans
        plan = self._plan(
            name='GroupOnly', available_booking_engine=True, pricing_mode='per_guest', min_guests=3,
        )
        eligible = get_eligible_rate_plans(self.unit, self.start, self.end, channel='booking_engine')
        self.assertIn(plan, eligible)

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


class EarlyLateCheckinFeeTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('checkin_fee_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.check_in = date(2026, 8, 1)
        self.check_out = date(2026, 8, 5)

        self.plan = RatePlan.objects.create(
            owner=self.owner, name='P', early_checkin_enabled=True, late_checkout_enabled=True,
        )
        rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=self.check_in, end_date=self.check_out, price=1000
        )

    def test_early_checkin_fixed_mode_uses_tariff_amount(self):
        self.plan.early_checkin_mode = 'fixed'
        self.plan.early_checkin_fixed_amount = 300
        self.plan.save()
        fee = self.plan.calculate_early_checkin_fee(self.unit, self.check_in)
        self.assertEqual(fee, 300)

    def test_early_checkin_percent_mode_based_on_first_night(self):
        self.plan.early_checkin_mode = 'percent'
        self.plan.early_checkin_percent = 50
        self.plan.save()
        fee = self.plan.calculate_early_checkin_fee(self.unit, self.check_in)
        self.assertEqual(fee, 500)  # 50% от 1000

    def test_early_checkin_hourly_mode(self):
        self.plan.early_checkin_mode = 'hourly'
        self.plan.save()
        fee = self.plan.calculate_early_checkin_fee(self.unit, self.check_in, hours=6)
        self.assertEqual(fee, 250)  # 1000/24*6 = 250

    def test_late_checkout_percent_mode_based_on_last_night(self):
        rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit)
        RatePlanPeriod.objects.filter(rate_plan_unit=rpu).update(price=2000)
        self.plan.late_checkout_mode = 'percent'
        self.plan.late_checkout_percent = 10
        self.plan.save()
        # Последняя ночь брони — check_out - 1 день, всё ещё внутри периода
        fee = self.plan.calculate_late_checkout_fee(self.unit, self.check_out)
        self.assertEqual(fee, 200)  # 10% от 2000

    def test_late_checkout_hourly_mode(self):
        rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit)
        RatePlanPeriod.objects.filter(rate_plan_unit=rpu).update(price=2400)
        self.plan.late_checkout_mode = 'hourly'
        self.plan.save()
        fee = self.plan.calculate_late_checkout_fee(self.unit, self.check_out, hours=2)
        self.assertEqual(fee, 200)  # 2400/24*2 = 200


class EarlyLateCheckinOptionsPreviewTests(APITestCase):
    """Предпросмотр доступности раннего заезда/позднего выезда — до создания брони."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('checkin_preview_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.check_in = date(2026, 8, 5)
        self.check_out = date(2026, 8, 8)

        self.plan = RatePlan.objects.create(
            owner=self.owner, name='P', early_checkin_enabled=True, late_checkout_enabled=True,
            early_checkin_mode='percent', early_checkin_percent=50,
            late_checkout_mode='hourly',
        )
        rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=date(2026, 8, 1), end_date=date(2026, 8, 10), price=1000
        )

    def test_available_with_estimated_fee_for_percent_mode(self):
        from bookings.utils import get_early_late_checkin_options
        options = get_early_late_checkin_options(self.plan, self.unit, self.check_in, self.check_out)
        self.assertTrue(options['early_checkin']['available'])
        self.assertEqual(options['early_checkin']['estimated_fee'], 500)  # 50% от 1000

    def test_hourly_mode_available_but_no_estimated_fee(self):
        from bookings.utils import get_early_late_checkin_options
        options = get_early_late_checkin_options(self.plan, self.unit, self.check_in, self.check_out)
        self.assertTrue(options['late_checkout']['available'])
        self.assertIsNone(options['late_checkout']['estimated_fee'])

    def test_unavailable_when_period_disallows(self):
        from bookings.utils import get_early_late_checkin_options
        rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit)
        set_restriction(rpu, date(2026, 8, 1), date(2026, 8, 10), early_checkin_allowed=False, late_checkout_allowed=True)
        options = get_early_late_checkin_options(self.plan, self.unit, self.check_in, self.check_out)
        self.assertFalse(options['early_checkin']['available'])

    def test_unavailable_when_departure_conflict(self):
        from bookings.utils import get_early_late_checkin_options
        from bookings.models import Booking
        Booking.objects.create(
            unit=self.unit, rate_plan=self.plan, check_in=date(2026, 8, 1),
            check_out=self.check_in, guests_count=1,
        )
        options = get_early_late_checkin_options(self.plan, self.unit, self.check_in, self.check_out)
        self.assertFalse(options['early_checkin']['available'])


class CancellationPenaltyCalculationTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('penalty_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

    def _booking(self, rate_plan, check_in, total_price=1000):
        from bookings.models import Booking
        return Booking(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in,
            check_out=check_in + timedelta(days=3), guests_count=1, total_price=total_price,
        )

    def test_no_rate_plan_means_no_penalty(self):
        from bookings.utils import calculate_cancellation_penalty
        from bookings.models import Booking
        booking = Booking(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 4),
            guests_count=1, total_price=1000, is_manual=True,
        )
        self.assertEqual(calculate_cancellation_penalty(booking), 0)

    def test_within_free_cancellation_window_no_penalty(self):
        from django.utils import timezone
        from bookings.utils import calculate_cancellation_penalty
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', free_cancellation_days_before=5, cancellation_penalty_type='full'
        )
        check_in = (timezone.now() + timedelta(days=10)).date()
        booking = self._booking(plan, check_in)
        self.assertEqual(calculate_cancellation_penalty(booking), 0)

    def test_after_free_window_full_penalty(self):
        from django.utils import timezone
        from bookings.utils import calculate_cancellation_penalty
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', free_cancellation_days_before=5, cancellation_penalty_type='full'
        )
        check_in = (timezone.now() + timedelta(days=2)).date()
        booking = self._booking(plan, check_in, total_price=1000)
        self.assertEqual(calculate_cancellation_penalty(booking), 1000)

    def test_percent_penalty(self):
        from django.utils import timezone
        from bookings.utils import calculate_cancellation_penalty
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', free_cancellation_days_before=0,
            cancellation_penalty_type='percent', cancellation_penalty_percent=30,
        )
        check_in = (timezone.now() + timedelta(days=10)).date()
        booking = self._booking(plan, check_in, total_price=1000)
        self.assertEqual(calculate_cancellation_penalty(booking), 300)

    def test_fixed_penalty_capped_at_total(self):
        from django.utils import timezone
        from bookings.utils import calculate_cancellation_penalty
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', free_cancellation_days_before=0,
            cancellation_penalty_type='fixed', cancellation_penalty_amount=5000,
        )
        check_in = (timezone.now() + timedelta(days=10)).date()
        booking = self._booking(plan, check_in, total_price=1000)
        self.assertEqual(calculate_cancellation_penalty(booking), 1000)  # не больше total_price

    def test_first_night_penalty(self):
        from django.utils import timezone
        from bookings.utils import calculate_cancellation_penalty
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', free_cancellation_days_before=0, cancellation_penalty_type='first_night'
        )
        check_in = (timezone.now() + timedelta(days=10)).date()
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=check_in, end_date=check_in + timedelta(days=3), price=400
        )
        booking = self._booking(plan, check_in, total_price=1200)
        self.assertEqual(calculate_cancellation_penalty(booking), 400)


class RatePlanRestrictionSplittingTests(APITestCase):
    """set_restriction()/ensure_default_restrictions() — разбиение интервалов без пересечений."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('restriction_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.plan = RatePlan.objects.create(
            owner=self.owner, name='P', early_checkin_enabled=True, late_checkout_enabled=True,
        )
        self.rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)

    def _rows(self):
        return list(RatePlanRestriction.objects.filter(rate_plan_unit=self.rpu).order_by('start_date'))

    def test_ensure_default_fills_fully_uncovered_range(self):
        RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 10)))
        self.assertFalse(rows[0].sales_closed)
        self.assertTrue(rows[0].early_checkin_allowed)
        self.assertTrue(rows[0].late_checkout_allowed)

    def test_ensure_default_does_not_touch_existing_custom_row(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), sales_closed=True)
        # Цена создаётся ПОСЛЕ кастомной строки — ensure_default_restrictions
        # не должна её тронуть, т.к. вся дата уже покрыта.
        RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].sales_closed)

    def test_ensure_default_fills_only_the_gap(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 5), sales_closed=True)
        RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 5)))
        self.assertTrue(rows[0].sales_closed)
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 6), date(2026, 9, 10)))
        self.assertFalse(rows[1].sales_closed)

    def test_set_restriction_on_empty_range_creates_one_row(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 5), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].sales_closed)

    def test_set_restriction_containing_existing_row_deletes_it(self):
        set_restriction(self.rpu, date(2026, 9, 3), date(2026, 9, 5), sales_closed=True)
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 10)))
        self.assertTrue(rows[0].checkin_closed)
        self.assertFalse(rows[0].sales_closed)

    def test_set_restriction_inside_existing_row_splits_it(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 9, 4), date(2026, 9, 6), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 3)))
        self.assertTrue(rows[0].checkin_closed)
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 4), date(2026, 9, 6)))
        self.assertTrue(rows[1].sales_closed)
        self.assertEqual((rows[2].start_date, rows[2].end_date), (date(2026, 9, 7), date(2026, 9, 10)))
        self.assertTrue(rows[2].checkin_closed)

    def test_set_restriction_overlapping_only_start_trims_existing_row(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 8, 25), date(2026, 9, 3), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 8, 25), date(2026, 9, 3)))
        self.assertTrue(rows[0].sales_closed)
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 4), date(2026, 9, 10)))
        self.assertTrue(rows[1].checkin_closed)

    def test_set_restriction_overlapping_only_end_trims_existing_row(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 9, 8), date(2026, 9, 15), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 7)))
        self.assertTrue(rows[0].checkin_closed)
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 8), date(2026, 9, 15)))
        self.assertTrue(rows[1].sales_closed)

    def test_set_restriction_exact_match_replaces_row(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].sales_closed)
        self.assertFalse(rows[0].checkin_closed)

    def test_set_restriction_adjacent_non_overlapping_row_untouched(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 9, 11), date(2026, 9, 15), sales_closed=True)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 10)))
        self.assertTrue(rows[0].checkin_closed)
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 11), date(2026, 9, 15)))
        self.assertTrue(rows[1].sales_closed)

    def test_set_restriction_rejects_early_checkin_when_tariff_does_not_support_it(self):
        plan = RatePlan.objects.create(owner=self.owner, name='NoEarly')
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        with self.assertRaises(ValidationError):
            set_restriction(rpu, date(2026, 9, 1), date(2026, 9, 10), early_checkin_allowed=True)
        self.assertEqual(RatePlanRestriction.objects.filter(rate_plan_unit=rpu).count(), 0)

    def test_no_overlaps_survive_a_sequence_of_writes(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 20), checkin_closed=True)
        set_restriction(self.rpu, date(2026, 9, 5), date(2026, 9, 8), sales_closed=True)
        set_restriction(self.rpu, date(2026, 9, 15), date(2026, 9, 25), early_checkin_allowed=True)
        set_restriction(self.rpu, date(2026, 9, 3), date(2026, 9, 3), checkin_closed=True)
        rows = self._rows()
        for a, b in zip(rows, rows[1:]):
            self.assertLess(a.end_date, b.start_date, f'overlap between {a} and {b}')


class RatePlanCalendarApiTests(APITestCase):
    """GET /rate-plans/{id}/calendar/ — цена + ограничения + занятость сразу по нескольким юнитам."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('calendar_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P', early_checkin_enabled=True)
        self.rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_requires_query_params(self):
        resp = self.client.get(f'/api/v1/rate-plans/{self.plan.id}/calendar/')
        self.assertEqual(resp.status_code, 400)

    def test_unconnected_unit_returns_null_price_not_error(self):
        """Юнит не привязан к тарифу — теперь не 400, а price=null/occupied=null в ответе."""
        other_unit = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        resp = self.client.get(
            f'/api/v1/rate-plans/{self.plan.id}/calendar/'
            f'?unit_ids={other_unit.id}&start_date=2026-09-01&end_date=2026-09-05'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        day = resp.data[other_unit.id]['2026-09-01']
        self.assertIsNone(day['price'])
        self.assertIsNone(day['child_price'])
        self.assertIsNone(day['period_id'])
        self.assertIsNone(day['restriction_id'])
        self.assertIsNone(day['occupied'])
        self.assertFalse(day['sales_closed'])

    def test_unknown_unit_id_is_rejected(self):
        resp = self.client.get(
            f'/api/v1/rate-plans/{self.plan.id}/calendar/'
            f'?unit_ids=999999&start_date=2026-09-01&end_date=2026-09-05'
        )
        self.assertEqual(resp.status_code, 400)

    def test_returns_price_restrictions_and_occupancy_per_day(self):
        period = set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000, child_price=400)
        restriction = set_restriction(self.rpu, date(2026, 9, 5), date(2026, 9, 5), sales_closed=True)
        from bookings.models import Booking, BookingGuest
        from bookings.models import Guest
        guest = Guest.objects.create(
            created_by=self.owner, first_name='Иван', last_name='Иванов', email='i@example.com', phone='+70000000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.plan, check_in=date(2026, 9, 3), check_out=date(2026, 9, 4),
            guests_count=1,
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.get(
            f'/api/v1/rate-plans/{self.plan.id}/calendar/'
            f'?unit_ids={self.unit.id}&start_date=2026-09-01&end_date=2026-09-06'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        unit_calendar = resp.data[self.unit.id]
        day1 = unit_calendar['2026-09-01']
        self.assertEqual(float(day1['price']), 1000.0)
        self.assertEqual(float(day1['child_price']), 400.0)
        self.assertEqual(day1['period_id'], period.id)
        self.assertFalse(day1['sales_closed'])
        self.assertTrue(day1['early_checkin_allowed'])
        self.assertIsNone(day1['occupied'])

        occupied_day = unit_calendar['2026-09-03']['occupied']
        self.assertIsNotNone(occupied_day)
        self.assertEqual(occupied_day['booking_id'], booking.id)
        self.assertEqual(occupied_day['guest_name'], guest.get_full_name())
        self.assertEqual(occupied_day['status'], 'pending')
        self.assertEqual(float(occupied_day['amount_due']), 1000.0)  # ничего не оплачено
        self.assertIsNone(unit_calendar['2026-09-04']['occupied'])
        self.assertTrue(unit_calendar['2026-09-05']['sales_closed'])
        self.assertEqual(unit_calendar['2026-09-05']['restriction_id'], restriction.id)

    def test_multiple_units_in_one_request(self):
        unit2 = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=unit2)
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 2), price=1000)
        set_price_period(RatePlanUnit.objects.get(rate_plan=self.plan, unit=unit2), date(2026, 9, 1), date(2026, 9, 2), price=2000)

        resp = self.client.get(
            f'/api/v1/rate-plans/{self.plan.id}/calendar/'
            f'?unit_ids={self.unit.id},{unit2.id}&start_date=2026-09-01&end_date=2026-09-01'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data[self.unit.id]['2026-09-01']['price']), 1000.0)
        self.assertEqual(float(resp.data[unit2.id]['2026-09-01']['price']), 2000.0)

    def test_derived_plan_price_computed_via_source(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000, child_price=400)
        derived = RatePlan.objects.create(
            owner=self.owner, name='Derived', price_mode='derived',
            derived_from=self.plan, price_adjustment_percent=10,
        )
        RatePlanUnit.objects.create(rate_plan=derived, unit=self.unit)

        resp = self.client.get(
            f'/api/v1/rate-plans/{derived.id}/calendar/'
            f'?unit_ids={self.unit.id}&start_date=2026-09-01&end_date=2026-09-02'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        day = resp.data[self.unit.id]['2026-09-01']
        self.assertEqual(float(day['price']), 900.0)
        # derived-тариф не имеет собственного RatePlanPeriod — period_id не отдаётся
        self.assertIsNone(day['period_id'])
        # child_price источника НЕ каскадируется на derived — ребёнок на derived-тарифе
        # считается как взрослый (bookings.utils.get_child_nightly_price)
        self.assertIsNone(day['child_price'])

    def test_derived_chain_of_two_applies_both_adjustments(self):
        """self -> mid (derived, -10%) -> base (manual, 1000): self должен получить 1000*0.9*0.9=810."""
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 2), price=1000)
        mid = RatePlan.objects.create(
            owner=self.owner, name='Mid', price_mode='derived',
            derived_from=self.plan, price_adjustment_percent=10,
        )
        leaf = RatePlan.objects.create(
            owner=self.owner, name='Leaf', price_mode='derived',
            derived_from=mid, price_adjustment_percent=10,
        )
        RatePlanUnit.objects.create(rate_plan=leaf, unit=self.unit)

        resp = self.client.get(
            f'/api/v1/rate-plans/{leaf.id}/calendar/'
            f'?unit_ids={self.unit.id}&start_date=2026-09-01&end_date=2026-09-01'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data[self.unit.id]['2026-09-01']['price']), 810.0)


class ManagerScopedRatePlanTests(APITestCase):
    """Ограничение доступа менеджера к тарифам при ручном создании брони."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('mgr_scope_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        from accounts.testing_utils import create_manager_user
        self.manager = create_manager_user(self.owner, 'mgr_scope_manager')
        self.open_plan = RatePlan.objects.create(owner=self.owner, name='Open')
        self.restricted_plan = RatePlan.objects.create(owner=self.owner, name='ForFriends', restrict_to_managers=True)
        RatePlanUnit.objects.create(rate_plan=self.open_plan, unit=self.unit)
        RatePlanUnit.objects.create(rate_plan=self.restricted_plan, unit=self.unit)

    def _rate_plan_queryset_for(self, user):
        from bookings.serializers import BookingSerializer
        from unittest.mock import Mock
        request = Mock(user=user)
        serializer = BookingSerializer(context={'request': request})
        return serializer.fields['rate_plan'].queryset

    def test_manager_sees_unrestricted_plan(self):
        qs = self._rate_plan_queryset_for(self.manager)
        self.assertIn(self.open_plan, qs)

    def test_manager_does_not_see_restricted_plan_without_access(self):
        qs = self._rate_plan_queryset_for(self.manager)
        self.assertNotIn(self.restricted_plan, qs)

    def test_manager_sees_restricted_plan_when_allowed(self):
        self.restricted_plan.allowed_managers.add(self.manager)
        qs = self._rate_plan_queryset_for(self.manager)
        self.assertIn(self.restricted_plan, qs)

    def test_owner_sees_all_plans_regardless_of_restriction(self):
        qs = self._rate_plan_queryset_for(self.owner)
        self.assertIn(self.open_plan, qs)
        self.assertIn(self.restricted_plan, qs)


class RatePlanPeriodSplittingTests(APITestCase):
    """set_price_period() — та же логика разбиения интервалов, что и у restrictions, но для цены."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('period_split_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P')
        self.rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)

    def _rows(self):
        return list(RatePlanPeriod.objects.filter(rate_plan_unit=self.rpu).order_by('start_date'))

    def test_on_empty_range_creates_one_row(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 5), price=1000)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].price, 1000)

    def test_containing_existing_row_deletes_it(self):
        set_price_period(self.rpu, date(2026, 9, 3), date(2026, 9, 5), price=1000)
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=2000)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 10)))
        self.assertEqual(rows[0].price, 2000)

    def test_inside_existing_row_splits_it(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 9, 4), date(2026, 9, 6), price=2000)
        rows = self._rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual((rows[0].start_date, rows[0].end_date, rows[0].price), (date(2026, 9, 1), date(2026, 9, 3), 1000))
        self.assertEqual((rows[1].start_date, rows[1].end_date, rows[1].price), (date(2026, 9, 4), date(2026, 9, 6), 2000))
        self.assertEqual((rows[2].start_date, rows[2].end_date, rows[2].price), (date(2026, 9, 7), date(2026, 9, 10), 1000))

    def test_overlapping_only_start_trims_existing_row(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 8, 25), date(2026, 9, 3), price=500)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date, rows[0].price), (date(2026, 8, 25), date(2026, 9, 3), 500))
        self.assertEqual((rows[1].start_date, rows[1].end_date, rows[1].price), (date(2026, 9, 4), date(2026, 9, 10), 1000))

    def test_overlapping_only_end_trims_existing_row(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 9, 8), date(2026, 9, 15), price=500)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date, rows[0].price), (date(2026, 9, 1), date(2026, 9, 7), 1000))
        self.assertEqual((rows[1].start_date, rows[1].end_date, rows[1].price), (date(2026, 9, 8), date(2026, 9, 15), 500))

    def test_exact_match_replaces_row(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=2000)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].price, 2000)

    def test_adjacent_non_overlapping_row_untouched(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 9, 11), date(2026, 9, 15), price=2000)
        rows = self._rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].start_date, rows[0].end_date), (date(2026, 9, 1), date(2026, 9, 10)))
        self.assertEqual((rows[1].start_date, rows[1].end_date), (date(2026, 9, 11), date(2026, 9, 15)))

    def test_price_resolution_reflects_latest_split(self):
        """Проверка через get_price_for_unit_date — не только сырые строки, но и реальный расчёт цены."""
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        set_price_period(self.rpu, date(2026, 9, 4), date(2026, 9, 6), price=2000)
        self.assertEqual(self.plan.get_price_for_unit_date(self.unit, date(2026, 9, 2)), 1000)
        self.assertEqual(self.plan.get_price_for_unit_date(self.unit, date(2026, 9, 5)), 2000)
        self.assertEqual(self.plan.get_price_for_unit_date(self.unit, date(2026, 9, 9)), 1000)

    def test_no_overlaps_survive_a_sequence_of_writes(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 20), price=1000)
        set_price_period(self.rpu, date(2026, 9, 5), date(2026, 9, 8), price=2000)
        set_price_period(self.rpu, date(2026, 9, 15), date(2026, 9, 25), price=3000)
        set_price_period(self.rpu, date(2026, 9, 3), date(2026, 9, 3), price=4000)
        rows = self._rows()
        for a, b in zip(rows, rows[1:]):
            self.assertLess(a.end_date, b.start_date, f'overlap between {a} and {b}')

    def test_direct_create_bypassing_set_price_period_rejects_overlap(self):
        """
        clean()/save() должны отклонять пересечение даже в обход set_price_period()
        (прямое .objects.create(), админка, скрипты) — иначе get_price_for_unit_date()
        возвращала бы цену произвольной из пересекающихся строк.
        """
        RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        with self.assertRaises(ValidationError):
            RatePlanPeriod.objects.create(
                rate_plan_unit=self.rpu, start_date=date(2026, 9, 5), end_date=date(2026, 9, 15), price=2000
            )

    def test_direct_update_bypassing_set_price_period_rejects_overlap(self):
        RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        other = RatePlanPeriod.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 20), end_date=date(2026, 9, 25), price=2000
        )
        other.start_date = date(2026, 9, 5)
        with self.assertRaises(ValidationError):
            other.save()


class RatePlanPeriodApiUpdateTests(APITestCase):
    """PATCH через API должен разрешать пересечения так же, как create() — через set_price_period()."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('period_patch_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P')
        self.rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_patch_moving_period_into_another_resolves_overlap(self):
        set_price_period(self.rpu, date(2026, 9, 1), date(2026, 9, 10), price=1000)
        moved = set_price_period(self.rpu, date(2026, 9, 20), date(2026, 9, 25), price=2000)

        resp = self.client.patch(
            f'/api/v1/rate-plan-periods/{moved.id}/', {'start_date': '2026-09-05'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)

        rows = list(RatePlanPeriod.objects.filter(rate_plan_unit=self.rpu).order_by('start_date'))
        for a, b in zip(rows, rows[1:]):
            self.assertLess(a.end_date, b.start_date, f'overlap between {a} and {b}')
        self.assertEqual(self.plan.get_price_for_unit_date(self.unit, date(2026, 9, 7)), 2000)


class RatePlanRestrictionOverlapGuardTests(APITestCase):
    """Тот же guard (clean() + serializer.update()), что и для RatePlanPeriod, но для флагов."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('restriction_guard_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P')
        self.rpu = RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_direct_create_bypassing_set_restriction_rejects_overlap(self):
        RatePlanRestriction.objects.create(
            rate_plan_unit=self.rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), sales_closed=True
        )
        with self.assertRaises(ValidationError):
            RatePlanRestriction.objects.create(
                rate_plan_unit=self.rpu, start_date=date(2026, 9, 5), end_date=date(2026, 9, 15)
            )

    def test_patch_moving_restriction_into_another_resolves_overlap(self):
        set_restriction(self.rpu, date(2026, 9, 1), date(2026, 9, 10), sales_closed=True)
        moved = set_restriction(self.rpu, date(2026, 9, 20), date(2026, 9, 25), sales_closed=False)

        resp = self.client.patch(
            f'/api/v1/rate-plan-restrictions/{moved.id}/', {'start_date': '2026-09-05'}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)

        rows = list(RatePlanRestriction.objects.filter(rate_plan_unit=self.rpu).order_by('start_date'))
        for a, b in zip(rows, rows[1:]):
            self.assertLess(a.end_date, b.start_date, f'overlap between {a} and {b}')


class RatePlanAttachHotelTests(APITestCase):
    """attach_hotel — подключение тарифа сразу ко всем единицам отеля."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('attach_hotel_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit_a = Unit.objects.create(hotel=self.hotel, name='A', adult_capacity=2)
        self.unit_b = Unit.objects.create(hotel=self.hotel, name='B', adult_capacity=2)
        self.standalone_unit = Unit.objects.create(owner=self.owner, name='Standalone', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_attach_hotel_connects_all_units(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/attach_hotel/', {'hotel_id': self.hotel.id})
        self.assertEqual(resp.status_code, 201, resp.data)
        connected_unit_ids = set(
            RatePlanUnit.objects.filter(rate_plan=self.plan).values_list('unit_id', flat=True)
        )
        self.assertEqual(connected_unit_ids, {self.unit_a.id, self.unit_b.id})

    def test_attach_hotel_skips_already_connected_units(self):
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit_a)
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/attach_hotel/', {'hotel_id': self.hotel.id})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(RatePlanUnit.objects.filter(rate_plan=self.plan, unit=self.unit_a).count(), 1)

    def test_attach_hotel_rejects_foreign_hotel(self):
        other_owner = create_active_user('attach_hotel_other_owner', tariff=self.trial)
        foreign_hotel = Hotel.objects.create(user=other_owner, name='F', address='A', city='C', country='C')
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/attach_hotel/', {'hotel_id': foreign_hotel.id})
        self.assertEqual(resp.status_code, 404)


class RatePlanCreateInitialUnitIdsTests(APITestCase):
    """initial_unit_ids — подключение юнитов сразу при создании тарифа (без отдельного шага attach_unit)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('initial_units_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit_a = Unit.objects.create(hotel=self.hotel, name='A', adult_capacity=2)
        self.unit_b = Unit.objects.create(hotel=self.hotel, name='B', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_create_with_initial_unit_ids_attaches_units(self):
        resp = self.client.post('/api/v1/rate-plans/', data={
            'name': 'Тариф с юнитами', 'price_mode': 'manual',
            'initial_unit_ids': [self.unit_a.id, self.unit_b.id],
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(set(resp.data['unit_ids']), {self.unit_a.id, self.unit_b.id})
        rate_plan = RatePlan.objects.get(id=resp.data['id'])
        connected = set(RatePlanUnit.objects.filter(rate_plan=rate_plan).values_list('unit_id', flat=True))
        self.assertEqual(connected, {self.unit_a.id, self.unit_b.id})

    def test_create_without_initial_unit_ids_attaches_nothing(self):
        resp = self.client.post('/api/v1/rate-plans/', data={'name': 'Тариф без юнитов', 'price_mode': 'manual'})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['unit_ids'], [])

    def test_duplicate_ids_in_list_do_not_error(self):
        resp = self.client.post('/api/v1/rate-plans/', data={
            'name': 'Тариф с дублями', 'price_mode': 'manual',
            'initial_unit_ids': [self.unit_a.id, self.unit_a.id],
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['unit_ids'], [self.unit_a.id])

    def test_foreign_unit_id_rejects_and_rolls_back_whole_rate_plan(self):
        other_owner = create_active_user('initial_units_other_owner', tariff=self.trial)
        foreign_unit = Unit.objects.create(owner=other_owner, name='Foreign', adult_capacity=2)

        resp = self.client.post('/api/v1/rate-plans/', data={
            'name': 'Тариф с чужим юнитом', 'price_mode': 'manual',
            'initial_unit_ids': [self.unit_a.id, foreign_unit.id],
        })
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertFalse(RatePlan.objects.filter(name='Тариф с чужим юнитом').exists())
        self.assertFalse(RatePlanUnit.objects.filter(unit=self.unit_a).exists())

    def test_initial_unit_ids_rejected_on_update(self):
        plan = RatePlan.objects.create(owner=self.owner, name='Существующий', price_mode='manual')
        resp = self.client.patch(f'/api/v1/rate-plans/{plan.id}/', data={
            'initial_unit_ids': [self.unit_a.id],
        }, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertFalse(RatePlanUnit.objects.filter(rate_plan=plan).exists())


class GuaranteeAmountCalculationTests(APITestCase):
    """RatePlan.calculate_guarantee_amount() — гарантия бронирования (предоплата)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('guarantee_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

    def test_none_guarantee_returns_zero(self):
        plan = RatePlan.objects.create(owner=self.owner, name='P', guarantee_type='none')
        amount = plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('1000'))
        self.assertEqual(amount, Decimal('0'))

    def test_fixed_capped_at_total_price(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', guarantee_type='prepayment',
            guarantee_prepayment_type='fixed', guarantee_prepayment_fixed_amount=Decimal('2000'),
        )
        self.assertEqual(
            plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('1000')), Decimal('1000.00')
        )
        self.assertEqual(
            plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('5000')), Decimal('2000.00')
        )

    def test_percent_from_total(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', guarantee_type='prepayment',
            guarantee_prepayment_type='percent', guarantee_prepayment_percent_base='total',
            guarantee_prepayment_percent=Decimal('30'),
        )
        self.assertEqual(
            plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('1000')), Decimal('300.00')
        )

    def test_percent_from_first_night(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', price_mode='manual', guarantee_type='prepayment',
            guarantee_prepayment_type='percent', guarantee_prepayment_percent_base='first_night',
            guarantee_prepayment_percent=Decimal('50'),
        )
        rpu = RatePlanUnit.objects.create(rate_plan=plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000
        )
        # Общая цена брони (3 ночи) была бы 3000, но база — цена первой ночи (1000) -> 50% = 500
        amount = plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('3000'))
        self.assertEqual(amount, Decimal('500.00'))

    def test_rounding_applied(self):
        plan = RatePlan.objects.create(
            owner=self.owner, name='P', guarantee_type='prepayment',
            guarantee_prepayment_type='percent', guarantee_prepayment_percent_base='total',
            guarantee_prepayment_percent=Decimal('33'), price_rounding='100',
        )
        # 33% от 1000 = 330, округление до 100 -> 300
        amount = plan.calculate_guarantee_amount(self.unit, date(2026, 9, 1), Decimal('1000'))
        self.assertEqual(amount, Decimal('300.00'))


class RatePlanBulkSetPricesTests(APITestCase):
    """set_prices — массовая простановка цены на период сразу для всех/выбранных единиц тарифа."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('bulk_prices_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit_a = Unit.objects.create(hotel=self.hotel, name='A', adult_capacity=2)
        self.unit_b = Unit.objects.create(hotel=self.hotel, name='B', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P', price_mode='manual')
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit_a)
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit_b)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_set_prices_applies_to_all_connected_units(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(len(resp.data), 2)
        for unit in (self.unit_a, self.unit_b):
            rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=unit)
            period = RatePlanPeriod.objects.get(rate_plan_unit=rpu)
            self.assertEqual(period.price, Decimal('1500'))

    def test_set_prices_applies_to_selected_units_only(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
            'unit_ids': [self.unit_a.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(len(resp.data), 1)
        rpu_b = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit_b)
        self.assertFalse(RatePlanPeriod.objects.filter(rate_plan_unit=rpu_b).exists())

    def test_set_prices_rejected_without_connected_units(self):
        empty_plan = RatePlan.objects.create(owner=self.owner, name='Empty')
        resp = self.client.post(f'/api/v1/rate-plans/{empty_plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_set_prices_with_null_price_clears_existing_range(self):
        self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
        }, format='json')

        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': None,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data, [])
        for unit in (self.unit_a, self.unit_b):
            rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=unit)
            # price_mode=manual — период без цены невалиден, поэтому очистка
            # не создаёт null-период, а просто убирает строку целиком.
            self.assertFalse(RatePlanPeriod.objects.filter(rate_plan_unit=rpu).exists())

    def test_set_prices_without_price_key_also_clears(self):
        self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
        }, format='json')

        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data, [])
        rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit_a)
        self.assertFalse(RatePlanPeriod.objects.filter(rate_plan_unit=rpu).exists())

    def test_clearing_middle_of_range_leaves_price_on_both_sides(self):
        self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'price': '1500',
            'unit_ids': [self.unit_a.id],
        }, format='json')

        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_prices/', {
            'start_date': '2026-09-04', 'end_date': '2026-09-06', 'price': None,
            'unit_ids': [self.unit_a.id],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data, [])

        rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit_a)
        remaining = RatePlanPeriod.objects.filter(rate_plan_unit=rpu).order_by('start_date')
        self.assertEqual(len(remaining), 2)
        self.assertEqual((remaining[0].start_date.isoformat(), remaining[0].end_date.isoformat()),
                          ('2026-09-01', '2026-09-03'))
        self.assertEqual((remaining[1].start_date.isoformat(), remaining[1].end_date.isoformat()),
                          ('2026-09-07', '2026-09-10'))
        for period in remaining:
            self.assertEqual(period.price, Decimal('1500'))


class RatePlanBulkSetRestrictionsTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('bulk_restrictions_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit_a = Unit.objects.create(hotel=self.hotel, name='A', adult_capacity=2)
        self.unit_b = Unit.objects.create(hotel=self.hotel, name='B', adult_capacity=2)
        self.plan = RatePlan.objects.create(owner=self.owner, name='P', price_mode='manual')
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit_a)
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit_b)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_set_restrictions_applies_to_all_connected_units(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/set_restrictions/', {
            'start_date': '2026-09-01', 'end_date': '2026-09-10', 'sales_closed': True,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(len(resp.data), 2)
        for unit in (self.unit_a, self.unit_b):
            rpu = RatePlanUnit.objects.get(rate_plan=self.plan, unit=unit)
            restriction = RatePlanRestriction.objects.get(
                rate_plan_unit=rpu, start_date=date(2026, 9, 1), end_date=date(2026, 9, 10)
            )
            self.assertTrue(restriction.sales_closed)


class RatePlanDuplicateTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('duplicate_plan_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='A', adult_capacity=2)
        self.manager = create_active_user('duplicate_plan_manager', tariff=self.trial)
        self.plan = RatePlan.objects.create(
            owner=self.owner, name='Стандартный', cancellation_penalty_type='percent',
            cancellation_penalty_percent=Decimal('50'), restrict_to_managers=True,
        )
        self.plan.allowed_managers.set([self.manager])
        RatePlanUnit.objects.create(rate_plan=self.plan, unit=self.unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=RatePlanUnit.objects.get(rate_plan=self.plan, unit=self.unit),
            start_date=date(2026, 9, 1), end_date=date(2026, 9, 10), price=1000,
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_duplicate_copies_config_fields(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/duplicate/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['name'], 'Стандартный (копия)')
        self.assertEqual(resp.data['cancellation_penalty_type'], 'percent')
        self.assertEqual(float(resp.data['cancellation_penalty_percent']), 50.0)

        new_plan = RatePlan.objects.get(id=resp.data['id'])
        self.assertEqual(new_plan.owner, self.owner)
        self.assertEqual(list(new_plan.allowed_managers.all()), [self.manager])

    def test_duplicate_does_not_copy_units_or_periods(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/duplicate/')
        self.assertEqual(resp.status_code, 201, resp.data)
        new_plan = RatePlan.objects.get(id=resp.data['id'])
        self.assertFalse(RatePlanUnit.objects.filter(rate_plan=new_plan).exists())

    def test_duplicate_accepts_custom_name(self):
        resp = self.client.post(f'/api/v1/rate-plans/{self.plan.id}/duplicate/', {'name': 'Особый тариф'})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['name'], 'Особый тариф')


class RatePlanTariffLimitTests(APITestCase):
    """Лимит тарифных планов — по тарифу владельца, как max_hotels/max_widgets."""

    def test_limit_allows_up_to_max_then_rejects(self):
        tariff = make_tariff('__rate_plan_limit_test__', max_rate_plans=1)
        owner = create_active_user('rate_plan_limit_owner', tariff=tariff)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))

        r1 = self.client.post('/api/v1/rate-plans/', data={'name': 'Тариф A', 'price_mode': 'manual'})
        self.assertEqual(r1.status_code, 201, r1.data)

        r2 = self.client.post('/api/v1/rate-plans/', data={'name': 'Тариф B', 'price_mode': 'manual'})
        self.assertEqual(r2.status_code, 400, r2.data)

    def test_duplicate_also_respects_limit(self):
        tariff = make_tariff('__rate_plan_limit_dup_test__', max_rate_plans=1)
        owner = create_active_user('rate_plan_limit_dup_owner', tariff=tariff)
        plan = RatePlan.objects.create(owner=owner, name='Стандартный', price_mode='manual')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))

        resp = self.client.post(f'/api/v1/rate-plans/{plan.id}/duplicate/')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_trial_tariff_allows_rate_plans_by_default(self):
        owner = create_active_user('rate_plan_limit_trial', tariff=make_trial_tariff())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(owner))
        resp = self.client.post('/api/v1/rate-plans/', data={'name': 'Trial Plan', 'price_mode': 'manual'})
        self.assertEqual(resp.status_code, 201, resp.data)
