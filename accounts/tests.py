import io

from django.core.cache import cache
from django.utils import timezone
from datetime import timedelta
from rest_framework.test import APITestCase
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User, EmailConfirmation
from accounts.testing_utils import make_tariff, make_trial_tariff, create_active_user, create_frozen_user
from payments.models import Payment, PaymentProvider


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class RegistrationFlowTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid = make_tariff('__test_paid__', duration_days=30, price=499)

    def test_register_without_tariff_gets_trial_and_is_immediately_active_once_confirmed(self):
        resp = self.client.post('/api/v1/register/', data={
            'username': 'newbie', 'email': 'newbie@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

        user = User.objects.get(username='newbie')
        self.assertEqual(user.tariff_id, self.trial.id)
        self.assertIsNotNone(user.subscription_expires_at)
        self.assertTrue(user.has_active_subscription())
        self.assertFalse(user.is_active)  # ждёт подтверждения email

        confirmation = EmailConfirmation.objects.get(user=user)
        resp = self.client.get(f'/api/v1/confirm-email/{confirmation.token}/')
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

    def test_register_with_paid_tariff_leaves_account_frozen_until_payment(self):
        resp = self.client.post('/api/v1/register/', data={
            'username': 'wannabepro', 'email': 'wannabepro@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'tariff_id': self.paid.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

        user = User.objects.get(username='wannabepro')
        self.assertIsNone(user.tariff_id)
        self.assertIsNone(user.subscription_expires_at)
        self.assertFalse(user.has_active_subscription())

    def test_cannot_confirm_with_wrong_token(self):
        import uuid
        resp = self.client.get(f'/api/v1/confirm-email/{uuid.uuid4()}/')
        self.assertEqual(resp.status_code, 404)


class ResendConfirmationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.user = User.objects.create_user(
            username='unconfirmed', email='unconfirmed@test.local', password='TestPass123!', is_active=False
        )
        EmailConfirmation.objects.create(user=self.user)

    def test_resend_blocked_by_cooldown_right_after_creation(self):
        resp = self.client.post('/api/v1/resend-confirmation/', data={'email': 'unconfirmed@test.local'}, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_resend_works_after_cooldown_and_regenerates_token(self):
        confirmation = EmailConfirmation.objects.get(user=self.user)
        old_token = confirmation.token
        confirmation.created_at = timezone.now() - timedelta(seconds=61)
        confirmation.save(update_fields=['created_at'])

        resp = self.client.post('/api/v1/resend-confirmation/', data={'email': 'unconfirmed@test.local'}, format='json')
        self.assertEqual(resp.status_code, 200)

        confirmation.refresh_from_db()
        self.assertNotEqual(confirmation.token, old_token)

    def test_response_identical_for_nonexistent_email_no_enumeration(self):
        confirmation = EmailConfirmation.objects.get(user=self.user)
        confirmation.created_at = timezone.now() - timedelta(seconds=61)
        confirmation.save(update_fields=['created_at'])

        resp_real = self.client.post('/api/v1/resend-confirmation/', data={'email': 'unconfirmed@test.local'}, format='json')
        cache.clear()  # изолируем от throttle между двумя вызовами в этом тесте
        resp_fake = self.client.post('/api/v1/resend-confirmation/', data={'email': 'nobody@test.local'}, format='json')

        self.assertEqual(resp_real.status_code, 200)
        self.assertEqual(resp_fake.status_code, 200)
        self.assertEqual(resp_real.data, resp_fake.data)

    def test_throttle_blocks_after_three_requests_per_hour(self):
        cache.clear()
        statuses = []
        for i in range(4):
            resp = self.client.post('/api/v1/resend-confirmation/', data={'email': f'x{i}@test.local'}, format='json')
            statuses.append(resp.status_code)
        self.assertEqual(statuses[:3], [200, 200, 200])
        self.assertEqual(statuses[3], 429)


class LogoutBlacklistTests(APITestCase):
    def setUp(self):
        self.user = create_active_user('logoutuser')

    def test_logout_blacklists_refresh_token(self):
        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(token_resp.status_code, 200)
        access, refresh = token_resp.data['access'], token_resp.data['refresh']

        # refresh ещё живой
        r = self.client.post('/api/v1/token/refresh/', data={'refresh': refresh}, format='json')
        self.assertEqual(r.status_code, 200)

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        logout_resp = self.client.post('/api/v1/logout/', data={'refresh': refresh}, format='json')
        self.assertEqual(logout_resp.status_code, 205)

        r = self.client.post('/api/v1/token/refresh/', data={'refresh': refresh}, format='json')
        self.assertEqual(r.status_code, 401)


class TariffSubscribeTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.tariff_a = make_tariff('__test_plan_a__', duration_days=30, price=499,
                                     max_hotels=1, max_apartments=1, max_rooms=5, max_services=5)
        self.tariff_b = make_tariff('__test_plan_b__', duration_days=30, price=999,
                                     max_hotels=10, max_apartments=10, max_rooms=100, max_services=100)
        PaymentProvider.objects.get_or_create(
            slug='__test_provider__',
            defaults=dict(name='Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        self.user = create_active_user('subscriber', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_subscribe_creates_pending_payment(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)
        payment = Payment.objects.get(id=resp.data['id'])
        self.assertEqual(payment.payment_type, 'subscription')
        self.assertEqual(payment.tariff_id, self.tariff_a.id)
        self.assertEqual(payment.status, 'pending')
        self.assertEqual(payment.amount, self.tariff_a.price)

    def test_subscribe_again_same_tariff_is_idempotent(self):
        first = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        second = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data['id'], second.data['id'])

    def test_subscribe_different_tariff_blocked_while_pending(self):
        first = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_b.id}/subscribe/')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(int(resp.data['existing_payment_id']), first.data['id'])

    def test_cancel_pending_payment_unblocks_new_subscribe(self):
        first = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        cancel_resp = self.client.post(f'/api/v1/payments/{first.data["id"]}/cancel/')
        self.assertEqual(cancel_resp.status_code, 200)

        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_b.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_subscribe_blocked_when_over_tariff_limits(self):
        from hotels.models import Hotel
        Hotel.objects.create(user=self.user, name='H1', address='A', city='C', country='C')
        Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')

        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')  # max_hotels=1
        self.assertEqual(resp.status_code, 400)
        self.assertIn('hotels', resp.data.get('limits_exceeded', {}))

    def test_cannot_subscribe_to_trial_tariff(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.trial.id}/subscribe/')
        self.assertEqual(resp.status_code, 400)

    def test_webhook_activates_subscription(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        payment = Payment.objects.get(id=resp.data['id'])

        import json
        webhook_resp = self.client.post(
            f'/api/payments/webhook/{payment.provider.slug}/',
            data=json.dumps({'external_id': payment.external_id, 'status': 'paid'}),
            content_type='application/json',
        )
        self.assertEqual(webhook_resp.status_code, 200)

        self.user.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(self.user.tariff_id, self.tariff_a.id)
        self.assertTrue(self.user.has_active_subscription())


class HasActiveSubscriptionPermissionTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.active_user = create_active_user('activeguy', tariff=self.trial)
        self.frozen_user = create_frozen_user('frozenguy')
        superuser = User.objects.create_user(username='superguy', email='super@test.local', password='TestPass123!', is_active=True)
        superuser.is_superuser = True
        superuser.tariff = self.trial
        superuser.save()
        self.superuser = superuser

    def test_active_user_can_write(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.active_user))
        resp = self.client.post('/api/v1/hotels/', data={'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_frozen_user_can_read_but_not_write(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.frozen_user))
        get_resp = self.client.get('/api/v1/hotels/')
        self.assertEqual(get_resp.status_code, 200)

        post_resp = self.client.post('/api/v1/hotels/', data={'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C'}, format='json')
        self.assertEqual(post_resp.status_code, 403)

    def test_superuser_can_write_even_without_active_subscription(self):
        self.superuser.subscription_expires_at = None
        self.superuser.save()
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.post('/api/v1/services/', data={'name': 'S', 'price': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)


class AvatarTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('avatarguy', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _fake_png(self, name='avatar.png'):
        f = io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * 50)
        f.name = name
        return f

    def test_upload_replace_and_delete_avatar(self):
        resp = self.client.post('/api/v1/users/me/avatar/', data={'file': self._fake_png()}, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)

        me = self.client.get('/api/v1/users/me/')
        self.assertIsNotNone(me.data['avatar_url'])

        # Замена не должна упираться в лимит "1 файл"
        resp2 = self.client.post('/api/v1/users/me/avatar/', data={'file': self._fake_png('avatar2.png')}, format='multipart')
        self.assertEqual(resp2.status_code, 201, resp2.data)
        self.assertEqual(self.user.uploads.count(), 1)

        del_resp = self.client.delete('/api/v1/users/me/avatar/')
        self.assertEqual(del_resp.status_code, 204)

        me2 = self.client.get('/api/v1/users/me/')
        self.assertIsNone(me2.data['avatar_url'])
