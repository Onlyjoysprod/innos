from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_tariff, make_trial_tariff, create_active_user
from payments.models import Payment, PaymentProvider


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


class PaymentFilterTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid = make_tariff('__test_filter_plan__', duration_days=30, price=499)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_filter_provider__',
            defaults=dict(name='Filter Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        self.user = create_active_user('payer', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

        Payment.objects.create(
            user=self.user, provider=self.provider, amount=100, payment_type='balance',
            status='paid', customer_email=self.user.email,
        )
        sub_payment = Payment.objects.create(
            user=self.user, provider=self.provider, tariff=self.paid, amount=self.paid.price,
            payment_type='subscription', status='pending', customer_email=self.user.email,
        )
        self.subscription_payment_id = sub_payment.id

    def test_filter_by_payment_type(self):
        resp = self.client.get('/api/v1/payments/?payment_type=subscription')
        self.assertEqual(resp.status_code, 200)
        ids = [p['id'] for p in resp.data['results']]
        self.assertEqual(ids, [self.subscription_payment_id])

    def test_filter_by_status(self):
        resp = self.client.get('/api/v1/payments/?status=paid')
        self.assertEqual(resp.status_code, 200)
        statuses = {p['status'] for p in resp.data['results']}
        self.assertEqual(statuses, {'paid'})

    def test_filter_by_tariff_id(self):
        resp = self.client.get(f'/api/v1/payments/?tariff_id={self.paid.id}')
        self.assertEqual(resp.status_code, 200)
        ids = [p['id'] for p in resp.data['results']]
        self.assertEqual(ids, [self.subscription_payment_id])


class PaymentCancelTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_cancel_provider__',
            defaults=dict(name='Cancel Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        self.user = create_active_user('canceller', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_can_cancel_pending_payment(self):
        payment = Payment.objects.create(
            user=self.user, provider=self.provider, amount=100, payment_type='balance',
            status='pending', customer_email=self.user.email,
        )
        resp = self.client.post(f'/api/v1/payments/{payment.id}/cancel/')
        self.assertEqual(resp.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'canceled')

    def test_cannot_cancel_already_paid_payment(self):
        payment = Payment.objects.create(
            user=self.user, provider=self.provider, amount=100, payment_type='balance',
            status='paid', customer_email=self.user.email,
        )
        resp = self.client.post(f'/api/v1/payments/{payment.id}/cancel/')
        self.assertEqual(resp.status_code, 400)
