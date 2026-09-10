from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import (
    make_trial_tariff, make_tariff, create_active_user, create_manager_user, make_rate_plan_with_price,
)

User = get_user_model()
from hotels.models import Hotel
from units.models import Unit
from bookings.models import Guest, Booking, BookingGuest
from payments.models import Payment, PaymentProvider
from .models import Notification
from .services import notify_owner, notify_unit_stakeholders


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class NotificationServiceTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)

    def test_notify_owner_creates_notification(self):
        notify_owner(self.owner, 'subscription', 'subscription_expiring', 'Title', 'Body')
        self.assertEqual(Notification.objects.filter(recipient=self.owner).count(), 1)

    def test_unit_stakeholders_reaches_owner_always(self):
        notify_unit_stakeholders(self.unit, 'booking', 'booking_created', 'Title')
        self.assertTrue(Notification.objects.filter(recipient=self.owner).exists())

    def test_unrestricted_manager_with_category_enabled_receives(self):
        manager = create_manager_user(self.owner, 'notif_manager_full')
        notify_unit_stakeholders(self.unit, 'booking', 'booking_created', 'Title')
        self.assertTrue(Notification.objects.filter(recipient=manager).exists())

    def test_manager_without_category_enabled_does_not_receive(self):
        manager = create_manager_user(self.owner, 'notif_manager_nocat', manager_notification_categories=['payment'])
        notify_unit_stakeholders(self.unit, 'booking', 'booking_created', 'Title')
        self.assertFalse(Notification.objects.filter(recipient=manager).exists())

    def test_restricted_manager_without_unit_access_does_not_receive(self):
        manager = create_manager_user(
            self.owner, 'notif_manager_restricted', restrict_to_assigned_locations=True
        )
        notify_unit_stakeholders(self.unit, 'booking', 'booking_created', 'Title')
        self.assertFalse(Notification.objects.filter(recipient=manager).exists())

    def test_restricted_manager_with_unit_access_receives(self):
        from units.models import ManagerUnitAccess

        manager = create_manager_user(
            self.owner, 'notif_manager_granted', restrict_to_assigned_locations=True
        )
        ManagerUnitAccess.objects.create(manager=manager, unit=self.unit)
        notify_unit_stakeholders(self.unit, 'booking', 'booking_created', 'Title')
        self.assertTrue(Notification.objects.filter(recipient=manager).exists())


class NotificationApiTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_api_owner', tariff=self.trial)
        self.other = create_active_user('notif_api_other', tariff=self.trial)
        Notification.objects.create(recipient=self.owner, category='booking', event_type='booking_created', title='A')
        Notification.objects.create(recipient=self.owner, category='booking', event_type='booking_created', title='B')
        Notification.objects.create(recipient=self.other, category='booking', event_type='booking_created', title='C')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_list_only_own_notifications(self):
        resp = self.client.get('/api/v1/notifications/')
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 2)

    def test_unread_count(self):
        resp = self.client.get('/api/v1/notifications/unread-count/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['count'], 2)

    def test_mark_read(self):
        notification = Notification.objects.filter(recipient=self.owner).first()
        resp = self.client.post(f'/api/v1/notifications/{notification.id}/mark-read/')
        self.assertEqual(resp.status_code, 200)
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)
        self.assertIsNotNone(notification.read_at)

    def test_cannot_mark_other_users_notification_read(self):
        other_notification = Notification.objects.filter(recipient=self.other).first()
        resp = self.client.post(f'/api/v1/notifications/{other_notification.id}/mark-read/')
        self.assertEqual(resp.status_code, 404)

    def test_mark_all_read(self):
        resp = self.client.post('/api/v1/notifications/mark-all-read/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['updated'], 2)
        self.assertEqual(Notification.objects.filter(recipient=self.owner, is_read=False).count(), 0)


class SuperuserActAsInboxTests(APITestCase):
    """
    Суперпользователь должен видеть инбокс владельца, от чьего имени
    действует (X-Act-As-User), а не свой собственный (пустой). Менеджер
    же должен по-прежнему видеть СВОЙ инбокс, а не инбокс владельца его
    аккаунта — get_effective_owner() тут применяется только к суперпользователю.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('act_as_notif_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'act_as_notif_manager')
        Notification.objects.create(recipient=self.owner, category='booking', event_type='booking_created', title='O1')
        Notification.objects.create(recipient=self.manager, category='booking', event_type='booking_created', title='M1')

        superuser = User.objects.create_user(
            username='act_as_notif_super', email='act_as_notif_super@test.local',
            password='TestPass123!', is_active=True,
        )
        superuser.is_superuser = True
        superuser.save()
        self.superuser = superuser

    def test_superuser_without_act_as_sees_empty_inbox(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/notifications/')
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 0)

    def test_superuser_with_act_as_sees_owner_inbox(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/notifications/', HTTP_X_ACT_AS_USER=str(self.owner.id))
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['title'], 'O1')

    def test_manager_still_sees_own_inbox_not_owners(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))
        resp = self.client.get('/api/v1/notifications/')
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['title'], 'M1')


class BookingIntegrationTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_booking_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.check_in = date.today() + timedelta(days=10)
        self.check_out = self.check_in + timedelta(days=2)
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, self.check_in, self.check_out, 1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_booking_create_confirm_cancel_notify_owner(self):
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='ab@test.local', phone='+79990000000'
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, check_in=self.check_in, check_out=self.check_out,
            guests_count=1,
        )
        BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

        resp = self.client.post(f'/api/v1/bookings/{booking.id}/confirm/')
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(f'/api/v1/bookings/{booking.id}/cancel/')
        self.assertEqual(resp.status_code, 200)

        events = list(
            Notification.objects.filter(recipient=self.owner, category='booking').values_list('event_type', flat=True)
        )
        self.assertIn('booking_confirmed', events)
        self.assertIn('booking_canceled', events)


class WidgetBookingIntegrationTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache
        from widget.models import Widget

        # LocMemCache персистентен на весь прогон тестов — сбрасываем, чтобы
        # WidgetBookingThrottle (10/hour, по IP) не исчерпывался суммарно по
        # всем тестовым классам, создающим брони через виджет.
        cache.clear()
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_widget_owner', tariff=self.trial)
        self.widget = Widget.objects.create(user=self.owner, name='Notif Widget')
        self.hotel = Hotel.objects.create(
            user=self.owner, name='H', address='A', city='C', country='C', is_active=True
        )
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2, is_active=True)
        self.check_in = date.today() + timedelta(days=20)
        self.check_out = self.check_in + timedelta(days=3)
        make_rate_plan_with_price(
            self.owner, self.unit, self.check_in, self.check_out, 1000, available_booking_engine=True,
        )

    def test_widget_booking_creation_notifies_owner(self):
        resp = self.client.post(f'/api/widget/{self.widget.widget_key}/bookings/', data={
            'unit': self.unit.id,
            'check_in': str(self.check_in),
            'check_out': str(self.check_out),
            'guests_count': 2,
            'first_name': 'Ivan',
            'last_name': 'Petrov',
            'email': 'guest@test.local',
            'phone': '+79990000000',
        })
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(
            Notification.objects.filter(recipient=self.owner, event_type='booking_created').exists()
        )


class PaymentIntegrationTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_payment_owner', tariff=self.trial)
        self.hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_notif_provider__',
            defaults=dict(name='Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )

    def test_service_fee_payment_notifies_unit_stakeholders(self):
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-03', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )
        payment = Payment.objects.create(
            user=self.owner, provider=self.provider, booking=booking, amount=150,
            payment_type='service_fee', status='pending', customer_email='g@test.local',
        )
        payment.mark_as_paid()
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.owner, category='payment', event_type='payment_received'
            ).exists()
        )

    def test_subscription_payment_notifies_owner_only(self):
        payment = Payment.objects.create(
            user=self.owner, provider=self.provider, amount=500, tariff=self.trial,
            payment_type='subscription', status='pending', customer_email='g@test.local',
        )
        payment.mark_as_paid()
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.owner, category='subscription', event_type='subscription_payment_received'
            ).exists()
        )


class CheckSubscriptionsCommandTests(APITestCase):
    def test_expiring_and_expired_users_get_notified(self):
        trial = make_trial_tariff()
        expiring_owner = create_active_user('notif_expiring_owner', tariff=trial)
        expiring_owner.subscription_expires_at = timezone.now() + timedelta(days=1)
        expiring_owner.save()

        expired_owner = create_active_user('notif_expired_owner', tariff=trial)
        expired_owner.subscription_expires_at = timezone.now() - timedelta(hours=1)
        expired_owner.save()

        call_command('check_subscriptions')

        self.assertTrue(
            Notification.objects.filter(recipient=expiring_owner, event_type='subscription_expiring').exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=expired_owner, event_type='subscription_expired').exists()
        )

    def test_autorenew_insufficient_balance_goes_partially_into_debt(self):
        """
        Баланс больше никогда не блокирует автопродление — списывается что
        можно с баланса (без ухода в минус), остаток уходит в TariffDebt.
        """
        PaymentProvider.objects.get_or_create(
            slug='tariff_debt',
            defaults=dict(name='Тариф в долг', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.TariffDebtHandler')
        )
        paid_tariff = make_tariff('__test_paid_autorenew_debt__', price=500)
        owner = create_active_user(
            'notif_autorenew_poor', tariff=paid_tariff, auto_renew=True, balance=100, credit_enabled=True,
        )
        owner.subscription_expires_at = timezone.now() + timedelta(days=1)
        owner.save()

        call_command('check_subscriptions')

        payment = Payment.objects.get(user=owner, payment_type='subscription')
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.provider.slug, 'tariff_debt')

        owner.refresh_from_db()
        self.assertEqual(owner.balance, 0)

        from payments.models import TariffDebt
        debt = TariffDebt.objects.get(owner=owner, payment=payment)
        self.assertEqual(debt.amount, 400)

        self.assertFalse(
            Notification.objects.filter(
                recipient=owner, event_type='subscription_autorenew_failed'
            ).exists()
        )

    def test_autorenew_disabled_when_debt_reaches_limit(self):
        """Долг после автопродления достиг лимита плана — auto_renew выключается, шлётся уведомление."""
        PaymentProvider.objects.get_or_create(
            slug='tariff_debt',
            defaults=dict(name='Тариф в долг', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.TariffDebtHandler')
        )
        # Дефолтный лимит плана -20000 (accounts.models.TariffPlan.negative_balance_limit) —
        # одного автопродления по этой цене достаточно, чтобы его превысить.
        paid_tariff = make_tariff('__test_paid_autorenew_limit__', price=25000)
        owner = create_active_user(
            'notif_autorenew_limit', tariff=paid_tariff, auto_renew=True, balance=0, credit_enabled=True,
        )
        owner.subscription_expires_at = timezone.now() + timedelta(days=1)
        owner.save()

        call_command('check_subscriptions')

        owner.refresh_from_db()
        self.assertFalse(owner.auto_renew)
        self.assertTrue(
            Notification.objects.filter(
                recipient=owner, event_type='subscription_autorenew_debt_limit'
            ).exists()
        )

    def test_autorenew_insufficient_balance_skips_payment_when_credit_disabled(self):
        """
        credit_enabled=False (по умолчанию) — восстановленное прежнее (до
        долговой системы) поведение: платёж не создаётся вовсе, TariffDebt
        не начисляется, шлётся именно subscription_autorenew_failed.
        """
        paid_tariff = make_tariff('__test_paid_autorenew_no_credit__', price=500)
        owner = create_active_user(
            'notif_autorenew_no_credit', tariff=paid_tariff, auto_renew=True, balance=100,
            credit_enabled=False,
        )
        owner.subscription_expires_at = timezone.now() + timedelta(days=1)
        owner.save()

        call_command('check_subscriptions')

        self.assertFalse(Payment.objects.filter(user=owner, payment_type='subscription').exists())
        from payments.models import TariffDebt
        self.assertFalse(TariffDebt.objects.filter(owner=owner).exists())
        self.assertTrue(
            Notification.objects.filter(
                recipient=owner, event_type='subscription_autorenew_failed'
            ).exists()
        )

    def test_autorenew_sufficient_balance_charges_and_no_failure_notification(self):
        PaymentProvider.objects.get_or_create(
            slug='balance',
            defaults=dict(name='Баланс', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.BalanceHandler')
        )
        paid_tariff = make_tariff('__test_paid_autorenew_ok__', price=500)
        owner = create_active_user(
            'notif_autorenew_rich', tariff=paid_tariff, auto_renew=True, balance=1000,
        )
        owner.subscription_expires_at = timezone.now() + timedelta(days=1)
        owner.save()

        call_command('check_subscriptions')

        payment = Payment.objects.get(user=owner, payment_type='subscription')
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.provider.slug, 'balance')
        self.assertFalse(
            Notification.objects.filter(
                recipient=owner, event_type='subscription_autorenew_failed'
            ).exists()
        )


class StaffNotificationCategoriesTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('notif_staff_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'notif_staff_manager')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_patch_accepts_valid_subset(self):
        resp = self.client.patch(
            f'/api/v1/staff/{self.manager.id}/', {'manager_notification_categories': ['booking']}, format='json'
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.manager_notification_categories, ['booking'])

    def test_patch_rejects_subscription_category(self):
        resp = self.client.patch(
            f'/api/v1/staff/{self.manager.id}/',
            {'manager_notification_categories': ['booking', 'subscription']}, format='json'
        )
        self.assertEqual(resp.status_code, 400)

    def test_default_categories_are_all(self):
        self.assertEqual(set(self.manager.manager_notification_categories), {'booking', 'payment'})


class NotificationWebsocketTests(TransactionTestCase):
    def test_connect_with_valid_token_and_receive_push(self):
        import asyncio
        from channels.testing import WebsocketCommunicator
        from innos.asgi import application

        trial = make_trial_tariff()
        owner = create_active_user('notif_ws_owner', tariff=trial)
        token = str(RefreshToken.for_user(owner).access_token)

        async def run():
            communicator = WebsocketCommunicator(application, f'/ws/notifications/?token={token}')
            connected, _ = await communicator.connect()
            self.assertTrue(connected)

            from channels.db import database_sync_to_async
            await database_sync_to_async(notify_owner)(owner, 'booking', 'booking_created', 'Hello')

            message = await communicator.receive_json_from()
            self.assertEqual(message['title'], 'Hello')
            await communicator.disconnect()

        asyncio.run(run())

    def test_connect_without_token_is_rejected(self):
        import asyncio
        from channels.testing import WebsocketCommunicator
        from innos.asgi import application

        async def run():
            communicator = WebsocketCommunicator(application, '/ws/notifications/')
            connected, _ = await communicator.connect()
            self.assertFalse(connected)

        asyncio.run(run())

    def test_superuser_with_act_as_receives_owner_push(self):
        import asyncio
        from channels.testing import WebsocketCommunicator
        from innos.asgi import application

        trial = make_trial_tariff()
        owner = create_active_user('act_as_ws_owner', tariff=trial)
        superuser = User.objects.create_user(
            username='act_as_ws_super', email='act_as_ws_super@test.local',
            password='TestPass123!', is_active=True,
        )
        superuser.is_superuser = True
        superuser.save()
        token = str(RefreshToken.for_user(superuser).access_token)

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications/?token={token}&act_as={owner.id}'
            )
            connected, _ = await communicator.connect()
            self.assertTrue(connected)

            from channels.db import database_sync_to_async
            await database_sync_to_async(notify_owner)(owner, 'booking', 'booking_created', 'For owner')

            message = await communicator.receive_json_from()
            self.assertEqual(message['title'], 'For owner')
            await communicator.disconnect()

        asyncio.run(run())

    def test_superuser_with_invalid_act_as_is_rejected(self):
        import asyncio
        from channels.testing import WebsocketCommunicator
        from innos.asgi import application

        superuser = User.objects.create_user(
            username='act_as_ws_super_bad', email='act_as_ws_super_bad@test.local',
            password='TestPass123!', is_active=True,
        )
        superuser.is_superuser = True
        superuser.save()
        token = str(RefreshToken.for_user(superuser).access_token)

        async def run():
            communicator = WebsocketCommunicator(
                application, f'/ws/notifications/?token={token}&act_as=999999'
            )
            connected, _ = await communicator.connect()
            self.assertFalse(connected)

        asyncio.run(run())
