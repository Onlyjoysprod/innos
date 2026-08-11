from datetime import date

from django.core.files.base import File
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, make_tariff, create_active_user, make_test_image, make_rate_plan_with_price
from hotels.models import Hotel
from units.models import Unit, UnitCategory
from uploads.models import Upload


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


def _image(name='test.png'):
    return File(make_test_image(name), name=name)


class UnitModelValidationTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('unit_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(
            user=self.user, name='H', address='A', city='C', country='C',
            timezone='Europe/Moscow'
        )

    def test_cannot_create_without_hotel_or_owner(self):
        with self.assertRaises(Exception):
            Unit.objects.create(name='X', adult_capacity=1)

    def test_cannot_create_with_both_hotel_and_owner(self):
        with self.assertRaises(Exception):
            Unit.objects.create(hotel=self.hotel, owner=self.user, name='X', adult_capacity=1)

    def test_hotel_linked_unit_rejects_override_fields(self):
        """Единица отеля не должна дублировать поля вроде timezone — они всегда берутся у отеля."""
        with self.assertRaises(Exception):
            Unit.objects.create(hotel=self.hotel, name='X', adult_capacity=1, timezone='Europe/Moscow')

    def test_standalone_unit_requires_owner_and_accepts_overrides(self):
        unit = Unit.objects.create(
            owner=self.user, name='Standalone', adult_capacity=2,
            city='Sochi', address='Beach', country='RU',
            timezone='Europe/Moscow'
        )
        self.assertEqual(unit.get_effective('timezone'), 'Europe/Moscow')

    def test_standalone_unit_inherits_timezone_from_owner_when_not_set(self):
        unit = Unit.objects.create(
            owner=self.user, name='Standalone2', adult_capacity=2,
            city='Sochi', address='Beach', country='RU',
        )
        self.assertEqual(unit.get_effective('timezone'), self.user.timezone)

    def test_effective_inherits_from_hotel_for_hotel_linked_unit(self):
        unit = Unit.objects.create(hotel=self.hotel, name='Room', adult_capacity=2)
        self.assertEqual(unit.get_effective('timezone'), self.hotel.timezone)

    def test_effective_falls_back_to_owner_when_hotel_does_not_override(self):
        hotel_no_tz = Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel_no_tz, name='Room', adult_capacity=2)
        self.assertIsNone(hotel_no_tz.timezone)
        self.assertEqual(unit.get_effective('timezone'), self.user.timezone)

    def test_user_property_resolves_owner_both_ways(self):
        hotel_unit = Unit.objects.create(hotel=self.hotel, name='Room2', adult_capacity=2)
        standalone = Unit.objects.create(
            owner=self.user, name='Standalone2', adult_capacity=2, city='C', address='A', country='C'
        )
        self.assertEqual(hotel_unit.user, self.user)
        self.assertEqual(standalone.user, self.user)

    def test_category_must_belong_to_same_hotel(self):
        other_hotel = Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')
        category = UnitCategory.objects.create(hotel=other_hotel, name='Cat')
        with self.assertRaises(Exception):
            Unit.objects.create(hotel=self.hotel, category=category, name='X', adult_capacity=1)

    def test_category_not_allowed_for_standalone_unit(self):
        category = UnitCategory.objects.create(hotel=self.hotel, name='Cat')
        with self.assertRaises(Exception):
            Unit.objects.create(
                owner=self.user, category=category, name='X', adult_capacity=1,
                city='C', address='A', country='C'
            )


class SharedMediaTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('media_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.category = UnitCategory.objects.create(hotel=self.hotel, name='Standard', use_shared_media=True)
        self.unit1 = Unit.objects.create(hotel=self.hotel, category=self.category, name='U1', adult_capacity=2)
        self.unit2 = Unit.objects.create(hotel=self.hotel, category=self.category, name='U2', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_units_use_category_media_when_shared(self):
        Upload.objects.create(category=self.category, file=_image('c.png'), media_type='image')
        self.assertEqual(self.unit1.get_effective_uploads().count(), 1)
        self.assertEqual(self.unit2.get_effective_uploads().count(), 1)

    def test_units_use_own_media_when_not_shared(self):
        self.category.use_shared_media = False
        self.category.save()
        Upload.objects.create(unit=self.unit1, file=_image('u1.png'), media_type='image')
        self.assertEqual(self.unit1.get_effective_uploads().count(), 1)
        self.assertEqual(self.unit2.get_effective_uploads().count(), 0)

    def test_media_endpoint_on_unit_reflects_shared_category_upload(self):
        resp = self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/media/',
            data={'file': [_image()], 'metadata': '[{}]'},
            format='multipart',
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        get_resp = self.client.get(f'/api/v1/units/{self.unit1.id}/media/')
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(len(get_resp.data), 1)


class TariffUnitLimitTests(APITestCase):
    """Единый лимит max_units считает вместе номера отелей и самостоятельные единицы."""

    def setUp(self):
        self.tariff = make_tariff('__unit_limit_test__', max_hotels=5, max_units=2)
        self.user = create_active_user('limited_user', tariff=self.tariff)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_limit_counts_hotel_and_standalone_units_together(self):
        r1 = self.client.post('/api/v1/units/', data={
            'hotel': self.hotel.id, 'name': 'U1', 'adult_capacity': 2,
        }, format='json')
        self.assertEqual(r1.status_code, 201, r1.data)

        r2 = self.client.post('/api/v1/units/', data={
            'name': 'Standalone', 'adult_capacity': 2, 'city': 'C', 'address': 'A', 'country': 'C',
            'check_in_time': '14:00', 'check_out_time': '12:00',
        }, format='json')
        self.assertEqual(r2.status_code, 201, r2.data)

        r3 = self.client.post('/api/v1/units/', data={
            'hotel': self.hotel.id, 'name': 'U3', 'adult_capacity': 2,
        }, format='json')
        self.assertEqual(r3.status_code, 400)
        self.assertIn('detail', r3.data)


class BookingOnUnitTests(APITestCase):
    """Регресс-проверка: IsOwner должен доставать владельца через unit.user и для самостоятельных единиц."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('booker', tariff=self.trial)
        self.other = create_active_user('other_booker', tariff=self.trial)
        self.standalone_unit = Unit.objects.create(
            owner=self.user, name='Standalone', adult_capacity=2, city='C', address='A', country='C'
        )
        self.rate_plan = make_rate_plan_with_price(
            self.user, self.standalone_unit, '2026-09-01', '2026-09-05', 1000
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _create_booking(self, email='guest@test.local'):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': email, 'phone': '+79990000000'
        }, format='json')
        guest_id = guest_resp.data['id']
        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.standalone_unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-09-01', 'check_out': '2026-09-05', 'guests_count': 1,
        }, format='json')
        return booking_resp

    def test_can_book_own_standalone_unit_and_edit_it(self):
        booking_resp = self._create_booking()
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)

        patch_resp = self.client.patch(
            f'/api/v1/bookings/{booking_resp.data["id"]}/', data={'comment': 'updated'}, format='json'
        )
        self.assertEqual(patch_resp.status_code, 200, patch_resp.data)

    def test_other_user_cannot_edit_booking_of_standalone_unit(self):
        booking_resp = self._create_booking(email='guest2@test.local')
        booking_id = booking_resp.data['id']

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.other))
        resp = self.client.patch(f'/api/v1/bookings/{booking_id}/', data={'comment': 'hack'}, format='json')
        self.assertIn(resp.status_code, (403, 404))


class UnitServicesBreakdownApiTests(APITestCase):
    def setUp(self):
        from services.models import Service
        from units.models import UnitService

        self.trial = make_trial_tariff()
        self.user = create_active_user('breakdown_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)

        self.wifi = Service.objects.create(user=self.user, name='Wi-Fi', price=0)
        self.breakfast = Service.objects.create(user=self.user, name='Завтрак', price=500)
        UnitService.objects.create(unit=self.unit, service=self.wifi, is_available=True)
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=True)

        self.rate_plan = make_rate_plan_with_price(self.user, self.unit, '2026-08-01', '2026-08-05', 1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_without_rate_plan_only_free_service_included(self):
        resp = self.client.get(f'/api/v1/units/{self.unit.id}/services_breakdown/')
        self.assertEqual(resp.status_code, 200)
        included_names = [s['name'] for s in resp.data['included']]
        optional_names = [s['name'] for s in resp.data['optional']]
        self.assertIn('Wi-Fi', included_names)
        self.assertIn('Завтрак', optional_names)

    def test_with_rate_plan_included_service_moves_to_included(self):
        self.rate_plan.included_services.add(self.breakfast)
        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/services_breakdown/?rate_plan_id={self.rate_plan.id}'
        )
        self.assertEqual(resp.status_code, 200)
        included_names = [s['name'] for s in resp.data['included']]
        optional_names = [s['name'] for s in resp.data['optional']]
        self.assertIn('Завтрак', included_names)
        self.assertNotIn('Завтрак', optional_names)

    def test_rate_plan_id_of_another_owner_is_rejected(self):
        """
        Баг из аудита безопасности: rate_plan_id резолвился без фильтра по
        владельцу — можно было подставить чужой тариф и увидеть состав его
        included_services. Теперь чужой rate_plan_id ведёт себя как
        несуществующий (404-эквивалент — ValidationError), а не раскрывает
        чужие данные.
        """
        other_owner = create_active_user('breakdown_other_owner', tariff=make_tariff('__breakdown_other_tariff__'))
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_unit = Unit.objects.create(hotel=other_hotel, name='OR', adult_capacity=2)
        other_rate_plan = make_rate_plan_with_price(other_owner, other_unit, '2026-08-01', '2026-08-05', 2000)

        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/services_breakdown/?rate_plan_id={other_rate_plan.id}'
        )
        self.assertEqual(resp.status_code, 400)


class CategoryServiceApiTests(APITestCase):
    """CRUD услуг на уровне категории (/api/v1/unit-categories/{id}/...) + UnitViewSet.effective_services."""

    def setUp(self):
        from services.models import Service

        self.trial = make_trial_tariff()
        self.user = create_active_user('category_service_api_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.category = UnitCategory.objects.create(hotel=self.hotel, name='Standard')
        self.unit = Unit.objects.create(hotel=self.hotel, category=self.category, name='R', adult_capacity=2)
        self.wifi = Service.objects.create(user=self.user, name='Wi-Fi', price=0)
        self.breakfast = Service.objects.create(user=self.user, name='Завтрак', price=500)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_add_service_connects_to_category_and_reaches_unit(self):
        resp = self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id, self.breakfast.id]}, format='json',
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(len(resp.data), 2)

        effective_resp = self.client.get(f'/api/v1/units/{self.unit.id}/effective_services/')
        self.assertEqual(effective_resp.status_code, 200)
        by_name = {row['service_name']: row for row in effective_resp.data}
        self.assertEqual(by_name['Wi-Fi']['source'], 'category')
        self.assertEqual(by_name['Завтрак']['source'], 'category')

    def test_add_service_duplicate_returns_409(self):
        self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        resp = self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        self.assertEqual(resp.status_code, 409)

    def test_update_service_changes_availability(self):
        self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        resp = self.client.patch(
            f'/api/v1/unit-categories/{self.category.id}/update_service/',
            data={'service_ids': [self.wifi.id], 'is_available': False}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(resp.data['updated'][0]['is_available'])

        effective_resp = self.client.get(f'/api/v1/units/{self.unit.id}/effective_services/')
        row = next(r for r in effective_resp.data if r['service_name'] == 'Wi-Fi')
        self.assertFalse(row['is_available'])

    def test_remove_service_deletes_category_connection(self):
        self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        resp = self.client.delete(
            f'/api/v1/unit-categories/{self.category.id}/remove_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        self.assertEqual(resp.status_code, 200, resp.data)

        effective_resp = self.client.get(f'/api/v1/units/{self.unit.id}/effective_services/')
        self.assertEqual(effective_resp.data, [])

    def test_services_action_lists_category_connections(self):
        self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        resp = self.client.get(f'/api/v1/unit-categories/{self.category.id}/services/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]['service_name'], 'Wi-Fi')

    def test_unit_level_service_overrides_category_in_effective_services(self):
        from units.models import UnitService
        self.client.post(
            f'/api/v1/unit-categories/{self.category.id}/add_service/',
            data={'service_ids': [self.breakfast.id], 'is_available': True}, format='json',
        )
        UnitService.objects.create(unit=self.unit, service=self.breakfast, is_available=False)

        effective_resp = self.client.get(f'/api/v1/units/{self.unit.id}/effective_services/')
        row = next(r for r in effective_resp.data if r['service_name'] == 'Завтрак')
        self.assertFalse(row['is_available'])
        self.assertEqual(row['source'], 'unit')

    def test_cannot_manage_services_of_other_owners_category(self):
        other_owner = create_active_user('other_category_service_owner', tariff=self.trial)
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_category = UnitCategory.objects.create(hotel=other_hotel, name='Other')
        resp = self.client.post(
            f'/api/v1/unit-categories/{other_category.id}/add_service/',
            data={'service_ids': [self.wifi.id]}, format='json',
        )
        self.assertEqual(resp.status_code, 404)  # чужая категория не видна в get_queryset()


class UnitCheckinOptionsApiTests(APITestCase):
    """Предпросмотр доступности раннего заезда/позднего выезда через API — до создания брони."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('checkin_preview_api_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(
            self.user, self.unit, '2026-08-01', '2026-08-10', 1000,
            early_checkin_enabled=True, early_checkin_mode='percent', early_checkin_percent=50,
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_requires_query_params(self):
        resp = self.client.get(f'/api/v1/units/{self.unit.id}/checkin_options/')
        self.assertEqual(resp.status_code, 400)

    def test_returns_availability_and_estimated_fee(self):
        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/checkin_options/'
            f'?rate_plan_id={self.rate_plan.id}&check_in=2026-08-05&check_out=2026-08-08'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data['early_checkin']['available'])
        self.assertEqual(float(resp.data['early_checkin']['estimated_fee']), 500.0)

    def test_unavailable_when_departure_conflict(self):
        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'g@test.local', 'phone': '+79990000000'
        }, format='json')
        self.client.post('/api/v1/bookings/', data={
            'unit': self.unit.id, 'rate_plan': self.rate_plan.id, 'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-08-01', 'check_out': '2026-08-05', 'guests_count': 1,
        }, format='json')

        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/checkin_options/'
            f'?rate_plan_id={self.rate_plan.id}&check_in=2026-08-05&check_out=2026-08-08'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data['early_checkin']['available'])

    def test_rate_plan_id_of_another_owner_is_rejected(self):
        """Тот же баг из аудита, что и в services_breakdown — rate_plan_id резолвился без фильтра по владельцу."""
        other_owner = create_active_user('checkin_preview_other_owner', tariff=make_tariff('__checkin_preview_other_tariff__'))
        other_hotel = Hotel.objects.create(user=other_owner, name='OH', address='A', city='C', country='C')
        other_unit = Unit.objects.create(hotel=other_hotel, name='OR', adult_capacity=2)
        other_rate_plan = make_rate_plan_with_price(other_owner, other_unit, '2026-08-01', '2026-08-10', 2000)

        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/checkin_options/'
            f'?rate_plan_id={other_rate_plan.id}&check_in=2026-08-05&check_out=2026-08-08'
        )
        self.assertEqual(resp.status_code, 400)


class UnitDuplicateTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('duplicate_unit_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='Original', adult_capacity=3, description='Desc')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_duplicate_copies_fields_with_copy_suffix(self):
        resp = self.client.post(f'/api/v1/units/{self.unit.id}/duplicate/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['name'], 'Original (копия)')
        self.assertEqual(resp.data['adult_capacity'], 3)
        self.assertNotEqual(resp.data['id'], self.unit.id)

    def test_duplicate_accepts_custom_name(self):
        resp = self.client.post(f'/api/v1/units/{self.unit.id}/duplicate/', {'name': 'Другое имя'})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['name'], 'Другое имя')

    def test_duplicate_rejected_over_tariff_unit_limit(self):
        limited_tariff = make_tariff('__test_duplicate_limit__', max_units=1)
        self.user.tariff = limited_tariff
        self.user.save()
        resp = self.client.post(f'/api/v1/units/{self.unit.id}/duplicate/')
        self.assertEqual(resp.status_code, 400)


class UnitPageSizeQueryParamTests(APITestCase):
    """?page_size= на /units/ и /unit-categories/ — обойти дефолтный PAGE_SIZE=20 одним запросом."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('page_size_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        for i in range(25):
            Unit.objects.create(hotel=self.hotel, name=f'R{i}', adult_capacity=2)
        for i in range(25):
            UnitCategory.objects.create(hotel=self.hotel, name=f'Cat{i}')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_default_page_size_is_20(self):
        resp = self.client.get('/api/v1/units/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['count'], 25)
        self.assertEqual(len(resp.data['results']), 20)

    def test_page_size_query_param_returns_full_list(self):
        resp = self.client.get('/api/v1/units/?page_size=100')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['results']), 25)

    def test_page_size_capped_at_max(self):
        resp = self.client.get('/api/v1/units/?page_size=1000')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['results']), 25)  # max_page_size=200, но всего 25 юнитов

    def test_unit_categories_also_support_page_size(self):
        resp = self.client.get('/api/v1/unit-categories/?page_size=100')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data['results']), 25)


class UnitAvailabilityBoundaryDayTests(APITestCase):
    """
    GET /api/v1/units/{id}/availability/ — граничный день check_out должен
    считаться занятым, если у брони уже одобрен requested_late_checkout.
    requested_early_checkin отдельного дня не добавляет — конфликт, который
    он создаёт (см. bookings.utils.is_available_for_dates), приходится на
    сам check_in брони, а тот и так уже занят как обычная первая ночь,
    независимо от флага; день ПЕРЕД check_in при этом не блокируется.
    """

    def setUp(self):
        from bookings.models import Booking

        self.Booking = Booking
        self.trial = make_trial_tariff()
        self.user = create_active_user('avail_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _availability(self, start, end):
        resp = self.client.get(
            f'/api/v1/units/{self.unit.id}/availability/?start_date={start}&end_date={end}'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        return resp.data

    def test_checkout_day_free_without_late_checkout(self):
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed',
        )
        data = self._availability('2026-08-01', '2026-08-06')
        self.assertTrue(data['2026-08-05'])  # день выезда свободен как обычно

    def test_checkout_day_occupied_with_approved_late_checkout(self):
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 1), check_out=date(2026, 8, 5), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed', requested_late_checkout=True,
        )
        data = self._availability('2026-08-01', '2026-08-07')
        self.assertFalse(data['2026-08-05'])
        # ночи и все прочие дни диапазона не задеты
        self.assertTrue(data['2026-08-06'])

    def test_day_before_checkin_stays_free_with_approved_early_checkin(self):
        """requested_early_checkin не блокирует день ДО check_in — только сам check_in
        (который и так уже занят как обычная первая ночь, независимо от флага)."""
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 5), check_out=date(2026, 8, 8), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed', requested_early_checkin=True,
        )
        data = self._availability('2026-08-01', '2026-08-06')
        self.assertTrue(data['2026-08-04'])  # день до заезда свободен
        self.assertFalse(data['2026-08-05'])  # сам check_in занят как обычно


class UnitListAvailabilityFilterTests(APITestCase):
    """
    GET /api/v1/units/?start_date=&end_date= (UnitFilter.filter_available,
    общий с WidgetUnitFilter) — занятость должна совпадать с
    bookings.utils.is_available_for_dates, а не наивным пересечением
    интервалов (check_in__lt=end_date, check_out__gt=start_date), которое
    пропускало конфликт requested_early_checkin/requested_late_checkout на
    граничный день.
    """

    def setUp(self):
        from bookings.models import Booking

        self.Booking = Booking
        self.trial = make_trial_tariff()
        self.user = create_active_user('unit_list_avail_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _search_ids(self, start, end):
        resp = self.client.get(f'/api/v1/units/?start_date={start}&end_date={end}')
        self.assertEqual(resp.status_code, 200, resp.data)
        return {u['id'] for u in resp.data['results']}

    def test_excludes_unit_with_early_checkin_conflict_on_search_end_date(self):
        """
        Баг из промпта фронта: бронь заезжает в conflict_day с одобренным
        requested_early_checkin — номер физически занят раньше стандартного
        часа заезда. Поиск, чей end_date совпадает с этим check_in, не
        должен вернуть этот юнит.
        """
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 26), check_out=date(2026, 8, 28), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed', requested_early_checkin=True,
        )
        self.assertEqual(self._search_ids('2026-08-25', '2026-08-26'), set())

    def test_excludes_unit_with_late_checkout_conflict_on_search_start_date(self):
        """Зеркало: requested_late_checkout соседней брони, выехавшей в start_date поиска."""
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 24), check_out=date(2026, 8, 26), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed', requested_late_checkout=True,
        )
        self.assertEqual(self._search_ids('2026-08-26', '2026-08-27'), set())

    def test_ordinary_handover_without_flags_does_not_exclude_unit(self):
        self.Booking.objects.create(
            unit=self.unit, check_in=date(2026, 8, 26), check_out=date(2026, 8, 28), guests_count=1,
            is_manual=True, total_price=1000, status='confirmed',
        )
        self.assertEqual(self._search_ids('2026-08-25', '2026-08-26'), {self.unit.id})
        self.assertEqual(self._search_ids('2026-08-28', '2026-08-29'), {self.unit.id})
