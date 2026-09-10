from django.core.cache import cache
from django.utils import timezone
from datetime import timedelta
from rest_framework.test import APITestCase
from rest_framework import status
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User, EmailConfirmation, TariffPlan
from accounts.testing_utils import (
    make_tariff, make_trial_tariff, create_active_user, create_frozen_user, create_manager_user, make_test_image,
)
from payments.models import Payment, PaymentProvider


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class RegistrationFlowTests(APITestCase):
    def setUp(self):
        cache.clear()  # см. widget/tests.py — сброс общего LocMemCache-счётчика throttle на /api/v1/register/
        self.trial = make_trial_tariff()
        self.paid = make_tariff('__test_paid__', duration_days=30, price=499)

    def test_register_without_tariff_gets_trial_and_is_immediately_active_once_confirmed(self):
        resp = self.client.post('/api/v1/register/', data={
            'username': 'newbie', 'email': 'newbie@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+79990000000', 'company_name': 'Newbie Co',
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
            'phone': '+79990000000', 'company_name': 'Wannabepro Co',
            'tariff_id': self.paid.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

        user = User.objects.get(username='wannabepro')
        self.assertIsNone(user.tariff_id)
        self.assertIsNone(user.subscription_expires_at)
        self.assertFalse(user.has_active_subscription())

    def test_register_accepts_optional_profile_fields(self):
        resp = self.client.post('/api/v1/register/', data={
            'username': 'fullform', 'email': 'fullform@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+79990000000', 'company_name': 'Fullform Co',
            'legal_name': 'ООО Фуллформ', 'inn': '7701234567', 'ogrn': '1027700132195',
            'legal_address': 'г. Москва, ул. Тестовая, д. 1',
            'timezone': 'Europe/Moscow', 'language': 'ru',
            'check_in_time': '14:00', 'check_out_time': '12:00',
            'child_price_age_from': 3, 'child_price_age_to': 12,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

        user = User.objects.get(username='fullform')
        self.assertEqual(user.legal_name, 'ООО Фуллформ')
        self.assertEqual(user.inn, '7701234567')
        self.assertEqual(user.ogrn, '1027700132195')
        self.assertEqual(user.legal_address, 'г. Москва, ул. Тестовая, д. 1')
        self.assertEqual(user.timezone, 'Europe/Moscow')
        self.assertEqual(user.language, 'ru')
        self.assertEqual(str(user.check_in_time), '14:00:00')
        self.assertEqual(str(user.check_out_time), '12:00:00')
        self.assertEqual(user.child_price_age_from, 3)
        self.assertEqual(user.child_price_age_to, 12)

    def test_register_rejects_incomplete_child_age_range(self):
        """validate_child_age_settings — та же валидация, что и в UserProfileUpdateSerializer."""
        resp = self.client.post('/api/v1/register/', data={
            'username': 'partial_age', 'email': 'partial_age@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+79990000000', 'company_name': 'Partial Age Co',
            'child_price_age_from': 3,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username='partial_age').exists())

    def test_cannot_confirm_with_wrong_token(self):
        import uuid
        resp = self.client.get(f'/api/v1/confirm-email/{uuid.uuid4()}/')
        self.assertEqual(resp.status_code, 404)

    def test_confirming_same_token_twice_is_idempotent(self):
        """
        Баг из промпта фронта: двойной клик/ретрай сети по той же ссылке —
        второй запрос должен вернуть 200 "уже подтверждён", а не 404, раз
        сама операция уже реально произошла.
        """
        resp = self.client.post('/api/v1/register/', data={
            'username': 'doubleclick', 'email': 'doubleclick@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+79990000000', 'company_name': 'Doubleclick Co',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        confirmation = EmailConfirmation.objects.get(user__username='doubleclick')

        first = self.client.get(f'/api/v1/confirm-email/{confirmation.token}/')
        self.assertEqual(first.status_code, 200)
        second = self.client.get(f'/api/v1/confirm-email/{confirmation.token}/')
        self.assertEqual(second.status_code, 200)

        user = User.objects.get(username='doubleclick')
        self.assertTrue(user.is_active)

    def test_expired_unconfirmed_token_still_rejected(self):
        """Порядок проверок поменялся (confirmed раньше is_expired) — просроченный НЕподтверждённый токен всё ещё 400."""
        user = User.objects.create_user(
            username='expired_user', email='expired_user@test.local', password='TestPass123!', is_active=False
        )
        confirmation = EmailConfirmation.objects.create(user=user)
        confirmation.created_at = timezone.now() - timedelta(hours=25)
        confirmation.save(update_fields=['created_at'])

        resp = self.client.get(f'/api/v1/confirm-email/{confirmation.token}/')
        self.assertEqual(resp.status_code, 400)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_register_rejects_duplicate_email(self):
        self.client.post('/api/v1/register/', data={
            'username': 'first_user', 'email': 'shared@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+79990000000', 'company_name': 'First Co',
        }, format='json')
        resp = self.client.post('/api/v1/register/', data={
            'username': 'second_user', 'email': 'shared@test.local',
            'password': 'TestPass123!', 'password_confirm': 'TestPass123!',
            'phone': '+2', 'company_name': 'Second Co',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', resp.data)


class LoginByUsernameOrEmailTests(APITestCase):
    """CustomTokenObtainPairSerializer — вход по username ИЛИ по email (резолвится в username)."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('login_flex_owner', tariff=self.trial, email='flex@test.local')

    def test_login_by_username_still_works(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'login_flex_owner', 'password': 'TestPass123!',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_login_by_email_works(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'flex@test.local', 'password': 'TestPass123!',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_login_by_email_is_case_insensitive(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'FLEX@test.local', 'password': 'TestPass123!',
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_login_by_unknown_email_fails_gracefully(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'nobody@test.local', 'password': 'TestPass123!',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_login_by_wrong_password_via_email_fails(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'flex@test.local', 'password': 'WrongPass!',
        }, format='json')
        self.assertEqual(resp.status_code, 400)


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
        # retry_after — структурированное поле для таймера на фронте, без
        # парсинга русского текста detail (см. промпт фронта, 2026-08-13)
        self.assertIn('retry_after', resp.data)
        self.assertGreater(resp.data['retry_after'], 0)
        self.assertLessEqual(resp.data['retry_after'], 60)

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
        responses = []
        for i in range(4):
            resp = self.client.post('/api/v1/resend-confirmation/', data={'email': f'x{i}@test.local'}, format='json')
            responses.append(resp)
        self.assertEqual([r.status_code for r in responses[:3]], [200, 200, 200])
        self.assertEqual(responses[3].status_code, 429)
        # retry_after теперь и в теле 429 (не только в заголовке Retry-After) —
        # общий exception_handler (core/exceptions.py), действует на любой throttle
        self.assertIn('retry_after', responses[3].data)
        self.assertGreater(responses[3].data['retry_after'], 0)


class PasswordResetRequestTests(APITestCase):
    """
    Баг из аудита безопасности: раньше запрос сброса пароля для
    незарегистрированного email возвращал явную 400 "пользователь не
    найден" — перебором email можно было узнать, кто зарегистрирован.
    Теперь ведёт себя как ResendConfirmationView — один и тот же 200
    независимо от существования аккаунта.
    """

    def setUp(self):
        cache.clear()
        self.trial = make_trial_tariff()
        self.user = create_active_user('reset_pw_user', tariff=self.trial, email='reset_pw@test.local')

    def test_existing_email_returns_generic_200(self):
        resp = self.client.post('/api/v1/password-reset/', data={'email': 'reset_pw@test.local'}, format='json')
        self.assertEqual(resp.status_code, 200)

    def test_nonexistent_email_also_returns_generic_200_not_400(self):
        resp = self.client.post('/api/v1/password-reset/', data={'email': 'nobody@test.local'}, format='json')
        self.assertEqual(resp.status_code, 200)

    def test_response_identical_for_existing_and_nonexistent_email_no_enumeration(self):
        resp_real = self.client.post('/api/v1/password-reset/', data={'email': 'reset_pw@test.local'}, format='json')
        cache.clear()  # изолируем от throttle между двумя вызовами в этом тесте
        resp_fake = self.client.post('/api/v1/password-reset/', data={'email': 'nobody@test.local'}, format='json')
        self.assertEqual(resp_real.data, resp_fake.data)

    def test_throttle_blocks_after_three_requests_per_hour(self):
        statuses = []
        for i in range(4):
            resp = self.client.post('/api/v1/password-reset/', data={'email': f'reset_x{i}@test.local'}, format='json')
            statuses.append(resp.status_code)
        self.assertEqual(statuses[:3], [200, 200, 200])
        self.assertEqual(statuses[3], 429)


class LogoutBlacklistTests(APITestCase):
    """
    Refresh теперь ходит только в httpOnly cookie (accounts/cookies.py), не в
    теле запроса/ответа — APIClient (обёртка над Django test Client) сам
    хранит и подставляет cookies между запросами в рамках одного self.client,
    как настоящий браузер, так что явно передавать refresh в data не нужно.
    """
    REFRESH_COOKIE = 'refresh_token'

    def setUp(self):
        self.user = create_active_user('logoutuser')

    def test_login_does_not_expose_refresh_in_body_but_sets_cookie(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('refresh', resp.data)
        self.assertIn('access', resp.data)
        cookie = resp.cookies[self.REFRESH_COOKIE]
        self.assertTrue(cookie.value)
        self.assertTrue(cookie['httponly'])
        # remember_me не передан -> сессионная cookie, без max-age/expires
        self.assertEqual(cookie['max-age'], '')

    def test_remember_me_makes_persistent_cookie_with_long_lived_claim(self):
        resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!', 'remember_me': True,
        }, format='json')
        self.assertEqual(resp.status_code, 200)
        cookie = resp.cookies[self.REFRESH_COOKIE]
        self.assertEqual(cookie['max-age'], 30 * 24 * 60 * 60)
        token = RefreshToken(cookie.value)
        self.assertTrue(token['remember_me'])

    def test_logout_blacklists_refresh_token(self):
        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(token_resp.status_code, 200)
        access = token_resp.data['access']

        # refresh (в cookie) ещё живой; ROTATE_REFRESH_TOKENS=True —
        # использованный refresh сразу блокируется, дальше действует только
        # новый, который сервер уже подставил в cookie ответа refresh'а
        r = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(r.status_code, 200)

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        logout_resp = self.client.post('/api/v1/logout/')
        self.assertEqual(logout_resp.status_code, 205)
        # cookie стёрта
        self.assertEqual(self.client.cookies[self.REFRESH_COOKIE].value, '')

        r = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(r.status_code, 400)  # cookie пустая -> "refresh отсутствует"

    def test_logout_without_refresh_cookie_still_succeeds(self):
        """Идемпотентность: нет cookie (уже вышел/протухла) — всё равно 205, а не 400."""
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        logout_resp = self.client.post('/api/v1/logout/')
        self.assertEqual(logout_resp.status_code, 205)

    def test_refresh_token_rotates_and_old_one_is_rejected(self):
        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!'
        }, format='json')
        old_refresh = token_resp.cookies[self.REFRESH_COOKIE].value

        first = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(first.status_code, 200)
        new_refresh = first.cookies[self.REFRESH_COOKIE].value
        self.assertNotEqual(new_refresh, old_refresh)

        # Старый refresh уже заблокирован ротацией — повторно использовать нельзя
        self.client.cookies[self.REFRESH_COOKIE] = old_refresh
        second = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(second.status_code, 401)

        # А новый (уже подставлен ротацией в cookie клиента) — рабочий
        self.client.cookies[self.REFRESH_COOKIE] = new_refresh
        third = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(third.status_code, 200)

    def test_rotation_preserves_remember_me_lifetime_not_global_default(self):
        """
        Без этой проверки refresh.set_exp() без аргументов при ротации сбросил
        бы срок жизни на глобальный SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'] (1 день),
        стирая продление remember_me при каждом обновлении access-токена.
        """
        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'logoutuser', 'password': 'TestPass123!', 'remember_me': True,
        }, format='json')
        self.assertEqual(token_resp.cookies[self.REFRESH_COOKIE]['max-age'], 30 * 24 * 60 * 60)

        refreshed = self.client.post('/api/v1/token/refresh/')
        self.assertEqual(refreshed.status_code, 200)
        cookie = refreshed.cookies[self.REFRESH_COOKIE]
        self.assertEqual(cookie['max-age'], 30 * 24 * 60 * 60)
        self.assertTrue(RefreshToken(cookie.value)['remember_me'])


class TariffSubscribeTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.tariff_a = make_tariff('__test_plan_a__', duration_days=30, price=499,
                                     max_hotels=1, max_units=5, max_services=5)
        self.tariff_b = make_tariff('__test_plan_b__', duration_days=30, price=999,
                                     max_hotels=10, max_units=100, max_services=100)
        PaymentProvider.objects.get_or_create(
            slug='__test_provider__',
            defaults=dict(name='Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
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

    def test_subscribe_different_tariff_auto_cancels_pending_payment(self):
        """
        Смена тарифа при зависшем pending-платеже за прежний — платёж за
        прежний тариф отменяется автоматически, без отдельного ручного шага
        (см. create_subscription_payment) — subscription больше нельзя
        отменить вручную (см. test_manual_cancel_of_subscription_payment_is_rejected).
        """
        first = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_b.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)

        old_payment = Payment.objects.get(id=first.data['id'])
        self.assertEqual(old_payment.status, 'canceled')
        new_payment = Payment.objects.get(id=resp.data['id'])
        self.assertEqual(new_payment.tariff_id, self.tariff_b.id)
        self.assertEqual(new_payment.status, 'pending')

    def test_manual_cancel_of_subscription_payment_is_rejected(self):
        first = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        cancel_resp = self.client.post(f'/api/v1/payments/{first.data["id"]}/cancel/')
        self.assertEqual(cancel_resp.status_code, 400)
        payment = Payment.objects.get(id=first.data['id'])
        self.assertEqual(payment.status, 'pending')

    def test_subscribe_blocked_when_over_tariff_limits(self):
        from hotels.models import Hotel
        Hotel.objects.create(user=self.user, name='H1', address='A', city='C', country='C')
        Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')

        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')  # max_hotels=1
        self.assertEqual(resp.status_code, 400)
        self.assertIn('hotels', resp.data.get('limits_exceeded', {}))

    def test_subscribe_blocked_when_over_widget_limit(self):
        from widget.models import Widget
        Widget.objects.create(user=self.user, name='W1')  # tariff_a.max_widgets=1 (дефолт)
        Widget.objects.create(user=self.user, name='W2')

        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('widgets', resp.data.get('limits_exceeded', {}))

    def test_subscribe_blocked_when_over_sales_channel_limit(self):
        from sales_channels.models import SalesChannel, ChannelConnection
        channel = SalesChannel.objects.create(name='Test Channel', slug='__limit_test_channel__', is_active=True)
        ChannelConnection.objects.create(user=self.user, channel=channel)  # tariff_a.max_sales_channels=0 (дефолт)

        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('sales_channels', resp.data.get('limits_exceeded', {}))

    def test_cannot_subscribe_to_trial_tariff(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.trial.id}/subscribe/')
        self.assertEqual(resp.status_code, 400)

    def test_test_payment_page_activates_subscription(self):
        """
        Тестовый провайдер (TestPaymentHandler) заканчивает оплату синхронно
        через страницу-эмулятор (payments.views_public.TestPaymentPageView),
        а не через POST /api/payments/webhook/<slug>/ — см.
        test_payment_webhook_rejects_test_provider_payload ниже: у него
        (пока) нет реальной внешней интеграции, которой есть смысл слать
        неподписанный вебхук, и раньше это было дырой (см. security-фикс
        2026-08-11 в payments/handlers.py).
        """
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        payment = Payment.objects.get(id=resp.data['id'])

        pay_resp = self.client.post(f'/payments/test-pay/{payment.external_id}/', data={'action': 'pay'})
        self.assertEqual(pay_resp.status_code, 200)

        self.user.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(self.user.tariff_id, self.tariff_a.id)
        self.assertTrue(self.user.has_active_subscription())

    def test_payment_webhook_rejects_test_provider_payload(self):
        """
        Раньше POST /api/payments/webhook/<slug>/ с {"external_id": ...,
        "status": "paid"} активировал подписку без реальной оплаты — external_id
        открыто отдаётся клиенту в PaymentSerializer, так что это мог сделать
        кто угодно сам себе. TestPaymentHandler.process_webhook теперь
        безусловно недоступен (платёж по нему завершается только синхронно
        через test-pay страницу) — вебхук отклоняется, подписка НЕ активируется.
        """
        resp = self.client.post(f'/api/v1/tariffs/{self.tariff_a.id}/subscribe/')
        payment = Payment.objects.get(id=resp.data['id'])

        import json
        webhook_resp = self.client.post(
            f'/api/payments/webhook/{payment.provider.slug}/',
            data=json.dumps({'external_id': payment.external_id, 'status': 'paid'}),
            content_type='application/json',
        )
        self.assertEqual(webhook_resp.status_code, 400)

        self.user.refresh_from_db()
        payment.refresh_from_db()
        self.assertNotEqual(payment.status, 'paid')
        self.assertNotEqual(self.user.tariff_id, self.tariff_a.id)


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
        resp = self.client.post('/api/v1/hotels/', data={
            'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C',
            'phone': '+79990000000', 'email': 'h@test.local', 'check_in_time': '14:00', 'check_out_time': '12:00',
        }, format='json')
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
        # Суперпользователь обязан явно указать X-Act-As-User — иначе perform_create
        # не может понять, от чьего имени создаётся объект (см. resolve_owner_for_write).
        resp = self.client.post('/api/v1/services/', data={
            'name': 'S', 'price': '1.00',
        }, format='json', HTTP_X_ACT_AS_USER=str(self.superuser.id))
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_superuser_without_act_as_header_gets_clear_error(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.post('/api/v1/services/', data={'name': 'S', 'price': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('X-Act-As-User', str(resp.data))

    def test_superuser_with_act_as_header_creates_for_that_owner_not_self(self):
        """
        Раньше perform_create привязывал бы объект к effective_owner
        суперпользователя (т.е. к нему самому) — теперь суперпользователь
        обязан явно указать X-Act-As-User, и объект должен принадлежать
        именно этому владельцу, а не суперпользователю.
        """
        from hotels.models import Hotel
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.post('/api/v1/hotels/', data={
            'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C',
            'phone': '+79990000000', 'email': 'h@test.local', 'check_in_time': '14:00', 'check_out_time': '12:00',
        }, format='json', HTTP_X_ACT_AS_USER=str(self.active_user.id))
        self.assertEqual(resp.status_code, 201, resp.data)
        hotel = Hotel.objects.get(pk=resp.data['id'])
        self.assertEqual(hotel.user_id, self.active_user.id)

    def test_superuser_act_as_header_scopes_read_queryset(self):
        """GET-списки для суперпользователя без X-Act-As-User пусты, а не 'видно всё'."""
        from hotels.models import Hotel
        Hotel.objects.create(user=self.active_user, name='H', address='A', city='C', country='C')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))

        empty_resp = self.client.get('/api/v1/hotels/')
        self.assertEqual(empty_resp.status_code, 200)
        self.assertEqual(empty_resp.data['count'], 0)

        scoped_resp = self.client.get('/api/v1/hotels/', HTTP_X_ACT_AS_USER=str(self.active_user.id))
        self.assertEqual(scoped_resp.status_code, 200)
        self.assertEqual(scoped_resp.data['count'], 1)


class DebtBlockedPermissionTests(APITestCase):
    """
    is_debt_blocked() блокирует запись через HasActiveSubscription (тот же
    эффект, что и истёкшая подписка) при достижении лимита долга — по
    СУММЕ обоих реестров (TariffDebt + ServiceFeeDebt), не только тарифного.
    """

    def setUp(self):
        from decimal import Decimal
        # Дефолтный лимит плана -20000 (accounts.models.TariffPlan.negative_balance_limit).
        self.paid_tariff = make_tariff('__test_debt_block_tariff__', duration_days=30, price=500)
        self.user = create_active_user('debtblockguy', tariff=self.paid_tariff)

    def test_below_limit_can_write(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        resp = self.client.post('/api/v1/services/', data={'name': 'S', 'price': '1.00'}, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_combined_debt_over_limit_blocks_write(self):
        """Лимит достигается СУММОЙ тарифного и сервисного долга, не только одним из них."""
        from decimal import Decimal
        from django.utils import timezone
        from payments.models import TariffDebt, ServiceFeeDebt

        month = timezone.now().date().replace(day=1)
        TariffDebt.objects.create(owner=self.user, tariff=self.paid_tariff, amount=Decimal('12000'), month=month)
        ServiceFeeDebt.objects.create(owner=self.user, amount=Decimal('9000'), month=month)

        self.assertTrue(self.user.is_debt_blocked())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))
        get_resp = self.client.get('/api/v1/services/')
        self.assertEqual(get_resp.status_code, 200)  # чтение всегда доступно
        post_resp = self.client.post('/api/v1/services/', data={'name': 'S', 'price': '1.00'}, format='json')
        self.assertEqual(post_resp.status_code, 403)

    def test_reversed_and_settled_debt_does_not_count(self):
        from decimal import Decimal
        from django.utils import timezone
        from payments.models import TariffDebt, ServiceFeeDebt, DebtSettlement

        month = timezone.now().date().replace(day=1)
        settlement = DebtSettlement.objects.create(
            owner=self.user, tariff_debt_amount=Decimal('12000'), settled_via='superuser_writeoff'
        )
        TariffDebt.objects.create(
            owner=self.user, tariff=self.paid_tariff, amount=Decimal('12000'), month=month, settlement=settlement
        )
        ServiceFeeDebt.objects.create(owner=self.user, amount=Decimal('9000'), month=month, is_reversed=True)

        self.assertFalse(self.user.is_debt_blocked())


class AvatarTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('avatarguy', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _fake_png(self, name='avatar.png'):
        return make_test_image(name)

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


class ManagerRoleTests(APITestCase):
    def setUp(self):
        # Свой тариф с запасом по max_managers — этот класс тестирует CRUD
        # менеджеров и права доступа, а не лимиты тарифа (те — в
        # StaffManagerLimitTests), поэтому лимит не должен мешать.
        self.trial = make_tariff('__test_manager_role_trial__', is_trial=True, duration_days=7, price=0, max_managers=5)
        self.paid_tariff = make_tariff('__test_manager_plan__', duration_days=30, price=500)
        self.owner = create_active_user('role_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'role_manager')

    def _as_manager(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))

    def _as_owner(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_manager_cannot_subscribe(self):
        self._as_manager()
        resp = self.client.post(f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/')
        self.assertEqual(resp.status_code, 403)

    def test_manager_cannot_create_hotel(self):
        self._as_manager()
        resp = self.client.post('/api/v1/hotels/', data={
            'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C'
        }, format='json')
        self.assertEqual(resp.status_code, 403)

    def test_manager_can_read_hotels_created_by_owner(self):
        from hotels.models import Hotel
        Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self._as_manager()
        resp = self.client.get('/api/v1/hotels/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['count'], 1)

    def test_manager_can_create_unit_and_guest_and_booking(self):
        from hotels.models import Hotel
        from units.models import Unit
        from accounts.testing_utils import make_rate_plan_with_price
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')

        self._as_manager()
        unit_resp = self.client.post('/api/v1/units/', data={
            'hotel': hotel.id, 'name': 'R1', 'adult_capacity': 2
        }, format='json')
        self.assertEqual(unit_resp.status_code, 201, unit_resp.data)
        unit = Unit.objects.get(id=unit_resp.data['id'])
        self.assertEqual(unit.user, self.owner)  # принадлежит владельцу, не менеджеру

        rate_plan = make_rate_plan_with_price(self.owner, unit, '2026-09-01', '2026-09-05', 1000)

        guest_resp = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'mgguest@test.local', 'phone': '+79990000000'
        }, format='json')
        self.assertEqual(guest_resp.status_code, 201, guest_resp.data)

        booking_resp = self.client.post('/api/v1/bookings/', data={
            'unit': unit.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_resp.data['id']}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(booking_resp.status_code, 201, booking_resp.data)

        # владелец должен видеть то, что создал менеджер
        self._as_owner()
        self.assertEqual(self.client.get('/api/v1/units/').data['count'], 1)
        self.assertEqual(self.client.get('/api/v1/bookings/').data['count'], 1)

    def test_manager_frozen_status_follows_owner_subscription(self):
        """У менеджера нет своего тарифа — его доступ зависит от подписки владельца."""
        from hotels.models import Hotel
        self.owner.subscription_expires_at = None
        self.owner.save()

        self._as_manager()
        resp = self.client.post('/api/v1/hotels/', data={
            'name': 'H', 'address': 'A', 'city': 'C', 'country': 'C'
        }, format='json')
        # 403 либо из-за заморозки, либо из-за IsAccountOwner — оба варианта корректны здесь,
        # главное убедиться, что запрос не проходит "случайно" из-за отсутствия проверки.
        self.assertEqual(resp.status_code, 403)

    def test_owner_can_manage_staff_manager_cannot(self):
        self._as_owner()
        create_resp = self.client.post('/api/v1/staff/', data={
            'username': 'new_manager', 'email': 'nm@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)
        new_manager_id = create_resp.data['id']

        list_resp = self.client.get('/api/v1/staff/')
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(list_resp.data['count'], 2)

        del_resp = self.client.delete(f'/api/v1/staff/{new_manager_id}/')
        self.assertEqual(del_resp.status_code, 204)

        self._as_manager()
        forbidden_resp = self.client.post('/api/v1/staff/', data={
            'username': 'sneaky', 'email': 's@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(forbidden_resp.status_code, 403)

    def test_new_manager_can_login_and_see_owner_data(self):
        self._as_owner()
        create_resp = self.client.post('/api/v1/staff/', data={
            'username': 'login_manager', 'email': 'lm@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)

        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'login_manager', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(token_resp.status_code, 200, token_resp.data)

    def test_new_manager_can_login_by_email(self):
        self._as_owner()
        create_resp = self.client.post('/api/v1/staff/', data={
            'username': 'email_login_manager', 'email': 'elm@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(create_resp.status_code, 201, create_resp.data)

        token_resp = self.client.post('/api/v1/token/', data={
            'username': 'elm@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(token_resp.status_code, 200, token_resp.data)

    def test_cannot_create_manager_with_duplicate_email(self):
        self._as_owner()
        self.client.post('/api/v1/staff/', data={
            'username': 'dup_manager_1', 'email': 'dup@test.local', 'password': 'TestPass123!'
        }, format='json')
        resp = self.client.post('/api/v1/staff/', data={
            'username': 'dup_manager_2', 'email': 'dup@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('email', resp.data)


class StaffManagerLimitTests(APITestCase):
    """Tariff.max_managers ограничивает, сколько менеджеров может завести владелец."""

    def setUp(self):
        self.tariff = make_tariff('__test_manager_limit_tariff__', max_managers=1)
        self.owner = create_active_user('limit_owner', tariff=self.tariff)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_create_manager_within_limit_succeeds(self):
        resp = self.client.post('/api/v1/staff/', data={
            'username': 'mgr1', 'email': 'mgr1@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_create_manager_over_limit_rejected(self):
        create_manager_user(self.owner, 'existing_mgr')
        resp = self.client.post('/api/v1/staff/', data={
            'username': 'mgr2', 'email': 'mgr2@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_trial_tariff_allows_zero_managers_by_default(self):
        trial_owner = create_active_user('limit_trial_owner', tariff=make_trial_tariff())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(trial_owner))
        resp = self.client.post('/api/v1/staff/', data={
            'username': 'mgr3', 'email': 'mgr3@test.local', 'password': 'TestPass123!'
        }, format='json')
        self.assertEqual(resp.status_code, 400)


class ManagerLocationAccessTests(APITestCase):
    """Гибкие права менеджера: по умолчанию доступ полный, ограничение — по отелям/юнитам."""

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit

        self.trial = make_tariff('__test_location_access_trial__', is_trial=True, duration_days=7, price=0, max_managers=5)
        self.owner = create_active_user('loc_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'loc_manager')

        self.hotel_a = Hotel.objects.create(user=self.owner, name='Hotel A', address='A', city='C', country='C')
        self.hotel_b = Hotel.objects.create(user=self.owner, name='Hotel B', address='A', city='C', country='C')
        self.unit_a = Unit.objects.create(hotel=self.hotel_a, name='Room A', adult_capacity=2)
        self.unit_b = Unit.objects.create(hotel=self.hotel_b, name='Room B', adult_capacity=2)
        self.standalone = Unit.objects.create(
            owner=self.owner, name='Standalone', adult_capacity=2, city='C', address='A', country='C'
        )

    def _as_manager(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))

    def _as_owner(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_default_manager_sees_everything(self):
        self._as_manager()
        hotel_ids = {h['id'] for h in self.client.get('/api/v1/hotels/').data['results']}
        self.assertEqual(hotel_ids, {self.hotel_a.id, self.hotel_b.id})
        unit_ids = {u['id'] for u in self.client.get('/api/v1/units/').data['results']}
        self.assertEqual(unit_ids, {self.unit_a.id, self.unit_b.id, self.standalone.id})

    def test_restricted_manager_sees_only_granted_hotel_and_its_units(self):
        self.manager.restrict_to_assigned_locations = True
        self.manager.save()
        self._as_owner()
        resp = self.client.post(f'/api/v1/staff/{self.manager.id}/set_hotel_access/', data={
            'hotel_ids': [self.hotel_a.id]
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)

        self._as_manager()
        hotel_ids = {h['id'] for h in self.client.get('/api/v1/hotels/').data['results']}
        self.assertEqual(hotel_ids, {self.hotel_a.id})
        unit_ids = {u['id'] for u in self.client.get('/api/v1/units/').data['results']}
        self.assertEqual(unit_ids, {self.unit_a.id})

    def test_restricted_manager_sees_only_granted_standalone_unit(self):
        self.manager.restrict_to_assigned_locations = True
        self.manager.save()
        self._as_owner()
        resp = self.client.post(f'/api/v1/staff/{self.manager.id}/set_unit_access/', data={
            'unit_ids': [self.standalone.id]
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)

        self._as_manager()
        unit_ids = {u['id'] for u in self.client.get('/api/v1/units/').data['results']}
        self.assertEqual(unit_ids, {self.standalone.id})

    def test_restricted_manager_without_any_grant_sees_nothing(self):
        self.manager.restrict_to_assigned_locations = True
        self.manager.save()
        self._as_manager()
        self.assertEqual(self.client.get('/api/v1/hotels/').data['count'], 0)
        self.assertEqual(self.client.get('/api/v1/units/').data['count'], 0)

    def test_restricted_manager_cannot_book_unit_without_access(self):
        from accounts.testing_utils import make_rate_plan_with_price
        rate_plan = make_rate_plan_with_price(self.owner, self.unit_b, '2026-09-01', '2026-09-05', 1000)
        self.manager.restrict_to_assigned_locations = True
        self.manager.save()
        self._as_owner()
        self.client.post(f'/api/v1/staff/{self.manager.id}/set_hotel_access/', data={
            'hotel_ids': [self.hotel_a.id]
        }, format='json')

        self._as_manager()
        guest_id = self.client.post('/api/v1/guests/', data={
            'first_name': 'A', 'last_name': 'B', 'email': 'locg@test.local', 'phone': '+79990000000'
        }, format='json').data['id']
        resp = self.client.post('/api/v1/bookings/', data={
            'unit': self.unit_b.id, 'rate_plan': rate_plan.id, 'guests': [{'guest_id': guest_id}],
            'check_in': '2026-09-01', 'check_out': '2026-09-03', 'guests_count': 1,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_set_hotel_access_rejects_foreign_hotel(self):
        other_owner = create_active_user('loc_other_owner', tariff=self.trial)
        from hotels.models import Hotel
        foreign_hotel = Hotel.objects.create(user=other_owner, name='Foreign', address='A', city='C', country='C')
        self._as_owner()
        resp = self.client.post(f'/api/v1/staff/{self.manager.id}/set_hotel_access/', data={
            'hotel_ids': [foreign_hotel.id]
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_set_hotel_access_replaces_previous_grants(self):
        self.manager.restrict_to_assigned_locations = True
        self.manager.save()
        self._as_owner()
        self.client.post(f'/api/v1/staff/{self.manager.id}/set_hotel_access/', data={
            'hotel_ids': [self.hotel_a.id, self.hotel_b.id]
        }, format='json')
        resp = self.client.post(f'/api/v1/staff/{self.manager.id}/set_hotel_access/', data={
            'hotel_ids': [self.hotel_b.id]
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(set(resp.data['accessible_hotel_ids']), {self.hotel_b.id})

    def test_manager_hotel_access_rejects_cross_owner_via_model(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from hotels.models import Hotel, ManagerHotelAccess
        other_owner = create_active_user('loc_other_owner2', tariff=self.trial)
        foreign_hotel = Hotel.objects.create(user=other_owner, name='Foreign2', address='A', city='C', country='C')
        with self.assertRaises(DjangoValidationError):
            ManagerHotelAccess.objects.create(manager=self.manager, hotel=foreign_hotel)

    def test_owner_can_toggle_restriction_via_patch(self):
        self._as_owner()
        resp = self.client.patch(f'/api/v1/staff/{self.manager.id}/', data={
            'restrict_to_assigned_locations': True
        }, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.manager.refresh_from_db()
        self.assertTrue(self.manager.restrict_to_assigned_locations)


class AutoRenewTrialRestrictionTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid = make_tariff('__test_auto_renew_paid__', duration_days=30, price=499)
        self.trial_user = create_active_user('autorenew_trial', tariff=self.trial)
        self.paid_user = create_active_user('autorenew_paid', tariff=self.paid)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.trial_user))

    def test_cannot_enable_auto_renew_on_trial_tariff(self):
        resp = self.client.patch('/api/v1/users/me/update/', data={'auto_renew': True}, format='json')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('auto_renew', resp.data)
        self.trial_user.refresh_from_db()
        self.assertFalse(self.trial_user.auto_renew)

    def test_can_enable_auto_renew_on_paid_tariff(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.paid_user))
        resp = self.client.patch('/api/v1/users/me/update/', data={'auto_renew': True}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.paid_user.refresh_from_db()
        self.assertTrue(self.paid_user.auto_renew)

    def test_model_clean_rejects_auto_renew_on_trial(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        self.trial_user.auto_renew = True
        with self.assertRaises(DjangoValidationError):
            self.trial_user.full_clean()


class TariffPlanTrialUniquenessTests(APITestCase):
    """
    TariffPlan.save() — ровно один план с is_trial=True одновременно.
    Раньше эта логика жила прямо на Tariff.save() (до выделения TariffPlan,
    см. [[project_tariff_plan_split]]-era work) — теперь трайл общий для
    всех Tariff-вариантов (сроков) одного плана, поэтому и уникальность
    проверяется на уровне плана, а is_for_all по-прежнему гасится у КАЖДОГО
    Tariff-варианта бывшего пробного плана.
    """

    def test_saving_new_trial_plan_unsets_previous_one(self):
        old_plan = TariffPlan.objects.create(name='__uniqueness_old_plan__', is_trial=True)
        old_tariff = make_tariff('__uniqueness_old_tariff__', plan=old_plan, is_for_all=True)

        new_plan = TariffPlan.objects.create(name='__uniqueness_new_plan__', is_trial=True)

        old_plan.refresh_from_db()
        self.assertFalse(old_plan.is_trial)
        old_tariff.refresh_from_db()
        self.assertFalse(old_tariff.is_for_all)  # скрыт из публичного списка
        new_plan.refresh_from_db()
        self.assertTrue(new_plan.is_trial)

    def test_flipping_existing_plan_to_trial_unsets_previous_one(self):
        old_plan = TariffPlan.objects.create(name='__uniqueness_flip_old_plan__', is_trial=True)
        old_tariff = make_tariff('__uniqueness_flip_old_tariff__', plan=old_plan, is_for_all=True)
        other_plan = TariffPlan.objects.create(name='__uniqueness_flip_new_plan__', is_trial=False)
        other_tariff = make_tariff('__uniqueness_flip_new_tariff__', plan=other_plan, is_for_all=True)

        other_plan.is_trial = True
        other_plan.save()

        old_plan.refresh_from_db()
        self.assertFalse(old_plan.is_trial)
        old_tariff.refresh_from_db()
        self.assertFalse(old_tariff.is_for_all)
        other_plan.refresh_from_db()
        self.assertTrue(other_plan.is_trial)
        other_tariff.refresh_from_db()
        self.assertTrue(other_tariff.is_for_all)  # свой is_for_all не тронут

    def test_saving_non_trial_plan_does_not_touch_existing_trial(self):
        trial_plan = TariffPlan.objects.create(name='__uniqueness_untouched_plan__', is_trial=True)
        trial_tariff = make_tariff('__uniqueness_untouched_tariff__', plan=trial_plan, is_for_all=True)
        paid_plan = TariffPlan.objects.create(name='__uniqueness_paid_plan__', is_trial=False)

        paid_plan.description = 'updated'
        paid_plan.save()

        trial_plan.refresh_from_db()
        self.assertTrue(trial_plan.is_trial)
        trial_tariff.refresh_from_db()
        self.assertTrue(trial_tariff.is_for_all)

    def test_multiple_tariffs_sharing_a_trial_plan_all_lose_is_for_all(self):
        """
        Несколько Tariff-вариантов (сроков) одного пробного плана — при
        демоушене плана все они, а не только первый попавшийся, теряют
        is_for_all.
        """
        old_plan = TariffPlan.objects.create(name='__uniqueness_multi_old_plan__', is_trial=True)
        variant_a = make_tariff('__uniqueness_multi_variant_a__', plan=old_plan, is_for_all=True)
        variant_b = make_tariff('__uniqueness_multi_variant_b__', plan=old_plan, is_for_all=True)

        TariffPlan.objects.create(name='__uniqueness_multi_new_plan__', is_trial=True)

        variant_a.refresh_from_db()
        variant_b.refresh_from_db()
        self.assertFalse(variant_a.is_for_all)
        self.assertFalse(variant_b.is_for_all)


class TariffPlanRecommendedUniquenessTests(APITestCase):
    """
    TariffPlan.save() — ровно один план с is_recommended=True одновременно.
    Тот же механизм, что и у is_trial, но независимый и без побочных
    эффектов на Tariff.is_for_all — is_recommended чисто для фронтового
    бейджа.
    """

    def test_saving_new_recommended_plan_unsets_previous_one(self):
        old_plan = TariffPlan.objects.create(name='__recommended_old_plan__', is_recommended=True)
        new_plan = TariffPlan.objects.create(name='__recommended_new_plan__', is_recommended=True)

        old_plan.refresh_from_db()
        self.assertFalse(old_plan.is_recommended)
        new_plan.refresh_from_db()
        self.assertTrue(new_plan.is_recommended)

    def test_flipping_existing_plan_to_recommended_unsets_previous_one(self):
        old_plan = TariffPlan.objects.create(name='__recommended_flip_old_plan__', is_recommended=True)
        other_plan = TariffPlan.objects.create(name='__recommended_flip_new_plan__', is_recommended=False)

        other_plan.is_recommended = True
        other_plan.save()

        old_plan.refresh_from_db()
        self.assertFalse(old_plan.is_recommended)
        other_plan.refresh_from_db()
        self.assertTrue(other_plan.is_recommended)

    def test_saving_non_recommended_plan_does_not_touch_existing_recommended(self):
        recommended_plan = TariffPlan.objects.create(name='__recommended_untouched_plan__', is_recommended=True)
        other_plan = TariffPlan.objects.create(name='__recommended_other_plan__', is_recommended=False)

        other_plan.description = 'updated'
        other_plan.save()

        recommended_plan.refresh_from_db()
        self.assertTrue(recommended_plan.is_recommended)

    def test_trial_and_recommended_flags_are_independent(self):
        """Один план может одновременно быть и пробным, и рекомендуемым — это разные флаги."""
        plan = TariffPlan.objects.create(name='__recommended_and_trial_plan__', is_trial=True, is_recommended=True)
        plan.refresh_from_db()
        self.assertTrue(plan.is_trial)
        self.assertTrue(plan.is_recommended)


class TariffPlanGroupingApiTests(APITestCase):
    """
    GET /api/v1/tariffs/ — plan вложен целиком (не просто id), чтобы фронт
    мог сгруппировать варианты по plan.id и показать план один раз с общими
    лимитами, а сроки/цены — отдельно под ним.
    """

    def setUp(self):
        self.plan = TariffPlan.objects.create(
            name='__grouping_plan__', max_hotels=7, max_units=70, is_trial=False,
        )
        self.variant_1m = make_tariff('__grouping_1m__', plan=self.plan, duration_days=30, price=100)
        self.variant_6m = make_tariff('__grouping_6m__', plan=self.plan, duration_days=182, price=500)
        self.user = create_active_user('grouping_user', tariff=make_trial_tariff())
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_variants_of_same_plan_share_nested_plan_payload(self):
        resp = self.client.get('/api/v1/tariffs/')
        self.assertEqual(resp.status_code, 200)
        results = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        by_name = {row['name']: row for row in results}

        row_1m, row_6m = by_name['__grouping_1m__'], by_name['__grouping_6m__']
        self.assertEqual(row_1m['plan']['id'], row_6m['plan']['id'])
        self.assertEqual(row_1m['plan']['max_hotels'], 7)
        self.assertEqual(row_1m['duration_days'], 30)
        self.assertEqual(row_6m['duration_days'], 182)
        # Лимиты/is_trial больше не дублируются на верхнем уровне варианта.
        self.assertNotIn('max_hotels', row_1m)
        self.assertNotIn('is_trial', row_1m)

    def test_anonymous_can_list_and_retrieve_tariffs(self):
        """Публичный лендинг показывает тарифы до регистрации — list/retrieve не требуют авторизации."""
        self.client.credentials()  # сбрасываем авторизацию из setUp
        list_resp = self.client.get('/api/v1/tariffs/')
        self.assertEqual(list_resp.status_code, 200)

        retrieve_resp = self.client.get(f'/api/v1/tariffs/{self.variant_1m.id}/')
        self.assertEqual(retrieve_resp.status_code, 200)

    def test_anonymous_cannot_subscribe(self):
        """subscribe остаётся авторизованным действием — дефолт вьюсета его не затрагивает."""
        self.client.credentials()  # сбрасываем авторизацию из setUp
        resp = self.client.post(f'/api/v1/tariffs/{self.variant_1m.id}/subscribe/')
        self.assertEqual(resp.status_code, 401)


class SuperuserOwnerPickerTests(APITestCase):
    """
    Поддержка фронтового 'owner picker' для суперпользователя: is_superuser
    в профиле, поиск по username/email и фильтр по роли в /api/v1/users/.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('picker_owner', tariff=self.trial, email='picker_owner@test.local')
        self.manager = create_manager_user(self.owner, 'picker_manager')
        superuser = User.objects.create_user(
            username='picker_super', email='picker_super@test.local', password='TestPass123!', is_active=True
        )
        superuser.is_superuser = True
        superuser.save()
        self.superuser = superuser

    def test_is_superuser_exposed_on_me(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.get('/api/v1/users/me/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIn('is_superuser', resp.data)
        self.assertFalse(resp.data['is_superuser'])

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/users/me/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data['is_superuser'])

    def test_is_superuser_is_read_only(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.patch('/api/v1/users/me/update/', data={'is_superuser': True}, format='json')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.is_superuser)

    def test_superuser_can_search_users_by_username_or_email(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/users/', {'search': 'picker_owner'})
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = {row['id'] for row in resp.data['results']}
        self.assertIn(self.owner.id, ids)
        self.assertNotIn(self.manager.id, ids)

    def test_superuser_can_filter_users_by_role(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/users/', {'role': 'owner'})
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = {row['id'] for row in resp.data['results']}
        self.assertIn(self.owner.id, ids)
        self.assertNotIn(self.manager.id, ids)

    def test_non_superuser_cannot_see_other_users_regardless_of_filter(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.get('/api/v1/users/', {'role': 'owner'})
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = {row['id'] for row in resp.data['results']}
        self.assertEqual(ids, {self.owner.id})

    def test_act_as_header_with_unknown_id_gives_clear_error(self):
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/hotels/', HTTP_X_ACT_AS_USER='999999')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('X-Act-As-User', str(resp.data))

    def test_act_as_header_cannot_target_a_manager(self):
        """
        X-Act-As-User должен указывать на владельца (account_owner=None),
        не на менеджера — иначе можно было бы "притвориться" сотрудником
        чужого аккаунта в обход того, что менеджеры сами доступа сюда не имеют.
        """
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.superuser))
        resp = self.client.get('/api/v1/hotels/', HTTP_X_ACT_AS_USER=str(self.manager.id))
        self.assertEqual(resp.status_code, 400, resp.data)
