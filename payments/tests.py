from decimal import Decimal

from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_tariff, make_trial_tariff, create_active_user
from payments.models import Payment, PaymentProvider
from payments.services import create_subscription_payment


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


class BalanceTopUpTests(APITestCase):
    """Регресс: пополнение баланса раньше начислялось дважды (см. Transaction.save())."""

    def setUp(self):
        self.trial = make_trial_tariff()
        PaymentProvider.objects.get_or_create(
            slug='__test_topup_provider__',
            defaults=dict(name='Topup Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='')
        )
        # Загружаем через queryset, а не берём объект из get_or_create напрямую —
        # иначе commission_percent/commission_fixed останутся обычным int/Decimal
        # вперемешку и self.provider.commission_percent / 100 даст float, а не Decimal.
        self.provider = PaymentProvider.objects.get(slug='__test_topup_provider__')
        self.user = create_active_user('topupper', tariff=self.trial)

    def test_balance_credited_exactly_once(self):
        before = self.user.balance
        payment = Payment.objects.create(
            user=self.user, provider=self.provider, amount=Decimal('100'), payment_type='balance',
            status='created', customer_email=self.user.email,
        )
        payment.calculate_commission()
        payment.save()
        payment.mark_as_paid()

        self.user.refresh_from_db()
        self.assertEqual(self.user.balance, before + payment.amount_after_commission)


class SubscriptionBalancePaymentTests(APITestCase):
    """Оплата/автопродление тарифа с баланса, когда средств достаточно."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid_tariff = make_tariff('__test_balance_plan__', duration_days=30, price=500)
        PaymentProvider.objects.get_or_create(
            slug='balance',
            defaults=dict(name='Баланс', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.BalanceHandler')
        )
        self.gateway, _ = PaymentProvider.objects.get_or_create(
            slug='__test_gateway__',
            defaults=dict(name='Test Gateway', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )

    def test_subscribe_pays_from_balance_when_sufficient(self):
        user = create_active_user('rich_user', tariff=self.trial, balance=Decimal('1000'))
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))

        resp = self.client.post(f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['status'], 'paid')
        self.assertEqual(resp.data['provider']['slug'], 'balance')

        user.refresh_from_db()
        self.assertEqual(user.balance, Decimal('500'))
        self.assertEqual(user.tariff_id, self.paid_tariff.id)
        self.assertTrue(user.has_active_subscription())

    def test_subscribe_falls_back_to_gateway_when_balance_insufficient(self):
        user = create_active_user('poor_user', tariff=self.trial, balance=Decimal('10'))
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))

        resp = self.client.post(f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['status'], 'pending')
        self.assertNotEqual(resp.data['provider']['slug'], 'balance')

        user.refresh_from_db()
        self.assertEqual(user.balance, Decimal('10'))  # ничего не списано, ждём внешнюю оплату

    def test_explicit_provider_bypasses_balance_priority(self):
        user = create_active_user('explicit_user', tariff=self.trial, balance=Decimal('1000'))
        payment = create_subscription_payment(user, self.paid_tariff, provider=self.gateway)
        self.assertEqual(payment.provider_id, self.gateway.id)
        self.assertEqual(payment.status, 'pending')

    def test_subscribe_endpoint_accepts_explicit_provider_id(self):
        """Фронт должен иметь возможность явно выбрать способ оплаты, а не только полагаться на авто-приоритет баланса."""
        user = create_active_user('choosy_user', tariff=self.trial, balance=Decimal('1000'))
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))

        resp = self.client.post(
            f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/', data={'provider_id': self.gateway.id}, format='json'
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data['provider']['id'], self.gateway.id)
        self.assertEqual(resp.data['status'], 'pending')

        user.refresh_from_db()
        self.assertEqual(user.balance, Decimal('1000'))  # баланс не тронут — явно выбрали шлюз

    def test_subscribe_rejects_unknown_provider_id(self):
        user = create_active_user('bad_provider_user', tariff=self.trial, balance=Decimal('1000'))
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(user))
        resp = self.client.post(
            f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/', data={'provider_id': 999999}, format='json'
        )
        self.assertEqual(resp.status_code, 400)


class SubscriptionCommissionTests(APITestCase):
    """Комиссия (эквайринга и платформы) не должна применяться к оплате тарифа."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid_tariff = make_tariff('__test_commission_plan__', duration_days=30, price=1000)
        PaymentProvider.objects.get_or_create(
            slug='__test_commission_provider__',
            defaults=dict(name='Commission Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('10'), commission_fixed=Decimal('50'), handler_class='')
        )
        self.user = create_active_user('commission_user', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_subscription_payment_has_zero_commission_despite_provider_fees(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(Decimal(resp.data['commission']), Decimal('0'))
        self.assertEqual(Decimal(resp.data['amount_after_commission']), Decimal(str(self.paid_tariff.price)))


class MinBalanceTopUpTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        PaymentProvider.objects.get_or_create(
            slug='__test_min_topup_provider__',
            defaults=dict(name='Min Topup Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='')
        )
        self.user = create_active_user('min_topup_user', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_topup_below_minimum_rejected(self):
        resp = self.client.post('/api/v1/payments/', data={
            'payment_type': 'balance', 'amount': '100', 'customer_email': self.user.email,
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_topup_at_minimum_accepted(self):
        resp = self.client.post('/api/v1/payments/', data={
            'payment_type': 'balance', 'amount': '500', 'customer_email': self.user.email,
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)


class RefundTests(APITestCase):
    def setUp(self):
        from accounts.testing_utils import create_manager_user
        from hotels.models import Hotel
        from units.models import Unit

        self.trial = make_trial_tariff()
        self.owner = create_active_user('refund_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'refund_manager')
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_refund_provider__',
            defaults=dict(name='Refund Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='')
        )
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', capacity=2)

    def _payment(self, **kwargs):
        defaults = dict(
            user=self.owner, provider=self.provider, amount=1000, payment_type='full',
            status='paid', customer_email='guest@test.local',
        )
        defaults.update(kwargs)
        return Payment.objects.create(**defaults)

    def test_owner_can_refund_paid_booking_payment(self):
        payment = self._payment()
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'refunded')

    def test_cannot_refund_unpaid_payment(self):
        payment = self._payment(status='pending')
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 400)

    def test_cannot_refund_subscription_payment(self):
        payment = self._payment(payment_type='subscription', booking=None)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 400)

    def test_manager_cannot_refund(self):
        payment = self._payment()
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 403)

    def test_refund_does_not_touch_balance(self):
        payment = self._payment()
        before = self.owner.balance
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.balance, before)

    def test_refund_without_booking_has_no_penalty(self):
        payment = self._payment(booking=None)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_amount']), 1000.0)

    def test_refund_applies_full_cancellation_penalty_after_free_window(self):
        from django.utils import timezone
        from datetime import timedelta
        from accounts.testing_utils import make_rate_plan_with_price
        from bookings.models import Booking

        check_in = (timezone.now() + timedelta(days=1)).date()
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, check_in, check_in + timedelta(days=3), 1000,
            free_cancellation_days_before=5, cancellation_penalty_type='full',
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in,
            check_out=check_in + timedelta(days=3), guests_count=1,
        )
        payment = self._payment(booking=booking, amount=3000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_penalty_amount']), 3000.0)
        self.assertEqual(float(resp.data['refund_amount']), 0.0)

    def test_refund_within_free_cancellation_window_no_penalty(self):
        from django.utils import timezone
        from datetime import timedelta
        from accounts.testing_utils import make_rate_plan_with_price
        from bookings.models import Booking

        check_in = (timezone.now() + timedelta(days=10)).date()
        rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, check_in, check_in + timedelta(days=3), 1000,
            free_cancellation_days_before=5, cancellation_penalty_type='full',
        )
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, check_in=check_in,
            check_out=check_in + timedelta(days=3), guests_count=1,
        )
        payment = self._payment(booking=booking, amount=3000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_amount']), 3000.0)
