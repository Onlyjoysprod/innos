from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import TariffPlan, Tariff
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
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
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
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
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


class PaymentCancelServiceFeeAndSubscriptionTests(APITestCase):
    """
    PaymentViewSet.cancel — специальные правила поверх общей created/pending
    проверки: service_fee (часовой cooldown + авто-отмена awaiting_payment
    брони) и subscription (нельзя вручную вовсе — см.
    accounts.tests.SubscribeApiTests.test_subscribe_different_tariff_auto_cancels_pending_payment,
    там она отменяется автоматически при оформлении нового тарифа).
    """

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking, Guest, BookingGuest
        from accounts.testing_utils import make_rate_plan_with_price

        self.timedelta = timedelta
        self.timezone = timezone

        self.trial = make_trial_tariff()
        self.owner = create_active_user('cancel_fee_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_cancel_fee_provider__',
            defaults=dict(name='Cancel Fee Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, total_price=1000, status='awaiting_payment',
        )
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B',
            email='cancel_fee@test.local', phone='+79990000000',
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        self.payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=400, payment_type='service_fee', status='pending',
            external_id='ext_cancel_fee_1', customer_email='cancel_fee@test.local',
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_cannot_cancel_service_fee_payment_within_first_hour(self):
        resp = self.client.post(f'/api/v1/payments/{self.payment.id}/cancel/')
        self.assertEqual(resp.status_code, 400)
        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(self.payment.status, 'pending')
        self.assertEqual(self.booking.status, 'awaiting_payment')

    def test_can_cancel_service_fee_payment_after_an_hour_and_booking_gets_canceled(self):
        self.payment.created_at = self.timezone.now() - self.timedelta(hours=1, minutes=1)
        self.payment.save(update_fields=['created_at'])

        resp = self.client.post(f'/api/v1/payments/{self.payment.id}/cancel/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(self.payment.status, 'canceled')
        self.assertEqual(self.booking.status, 'canceled')
        self.assertEqual(self.booking.cancellation_reason, 'payment_failed')

    def test_cannot_manually_cancel_subscription_payment(self):
        sub_payment = Payment.objects.create(
            user=self.owner, provider=self.provider, amount=500,
            payment_type='subscription', status='pending', customer_email=self.owner.email,
        )
        resp = self.client.post(f'/api/v1/payments/{sub_payment.id}/cancel/')
        self.assertEqual(resp.status_code, 400)
        sub_payment.refresh_from_db()
        self.assertEqual(sub_payment.status, 'pending')


class BalanceTopUpTests(APITestCase):
    """Регресс: пополнение баланса раньше начислялось дважды (см. Transaction.save())."""

    def setUp(self):
        self.trial = make_trial_tariff()
        PaymentProvider.objects.get_or_create(
            slug='__test_topup_provider__',
            defaults=dict(name='Topup Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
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

    def test_no_commission_charged_even_with_nonzero_provider_and_platform_commission(self):
        """Пополнение баланса — оплата владельца платформе напрямую, комиссии (эквайринга и платформы)
        здесь неприменимы, как и у payment_type=subscription."""
        from payments.models import PlatformCommission

        provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_topup_provider_with_fee__',
            defaults=dict(name='Topup Provider With Fee', config={}, is_active=True, is_default=False,
                          commission_percent=Decimal('2.9'), commission_fixed=Decimal('30'), handler_class='payments.handlers.TestPaymentHandler')
        )
        provider = PaymentProvider.objects.get(slug='__test_topup_provider_with_fee__')
        commission = PlatformCommission.objects.create(
            name='__test_topup_platform_commission__', commission_percent=Decimal('5'), is_active=True,
        )
        self.user.platform_commission = commission
        self.user.save()

        payment = Payment.objects.create(
            user=self.user, provider=provider, amount=Decimal('1000'), payment_type='balance',
            status='created', customer_email=self.user.email,
        )
        payment.calculate_commission()
        self.assertEqual(payment.commission, Decimal('0'))
        self.assertEqual(payment.amount_after_commission, Decimal('1000'))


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
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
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

    def test_explicit_balance_provider_rejected_when_insufficient(self):
        """
        Балансом можно оплатить тариф только целиком — частичная оплата с
        баланса при ПОКУПКЕ тарифа больше не предусмотрена (в отличие от
        погашения долга, где гибрид разрешён).
        """
        from rest_framework.exceptions import ValidationError

        user = create_active_user('balance_insufficient_user', tariff=self.trial, balance=Decimal('10'))
        balance_provider = PaymentProvider.objects.get(slug='balance')
        with self.assertRaises(ValidationError):
            create_subscription_payment(user, self.paid_tariff, provider=balance_provider)

    def test_explicit_tariff_debt_option_succeeds_within_limit(self):
        PaymentProvider.objects.get_or_create(
            slug='tariff_debt',
            defaults=dict(name='Тариф в долг', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.TariffDebtHandler')
        )
        debt_provider = PaymentProvider.objects.get(slug='tariff_debt')
        user = create_active_user('debt_choice_user', tariff=self.trial, balance=Decimal('0'), credit_enabled=True)

        payment = create_subscription_payment(user, self.paid_tariff, provider=debt_provider)
        self.assertEqual(payment.status, 'paid')

        from payments.models import TariffDebt
        from payments.services import get_total_outstanding_debt
        debt = TariffDebt.objects.get(owner=user, payment=payment)
        self.assertEqual(debt.amount, self.paid_tariff.price)
        self.assertEqual(get_total_outstanding_debt(user), self.paid_tariff.price)

        user.refresh_from_db()
        self.assertEqual(user.balance, Decimal('0'))  # долг не трогает баланс
        self.assertTrue(user.has_active_subscription())  # подписка активируется даже в долг

    def test_explicit_tariff_debt_option_rejected_over_limit(self):
        from rest_framework.exceptions import ValidationError

        PaymentProvider.objects.get_or_create(
            slug='tariff_debt',
            defaults=dict(name='Тариф в долг', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.TariffDebtHandler')
        )
        debt_provider = PaymentProvider.objects.get(slug='tariff_debt')
        expensive_tariff = make_tariff('__test_debt_over_limit__', duration_days=30, price=25000)
        user = create_active_user(
            'debt_over_limit_user', tariff=self.trial, balance=Decimal('0'), credit_enabled=True
        )

        with self.assertRaises(ValidationError):
            create_subscription_payment(user, expensive_tariff, provider=debt_provider)

    def test_explicit_tariff_debt_option_rejected_when_credit_disabled(self):
        """credit_enabled — эталон правды: выключен у владельца — опция «в долг» недоступна вообще."""
        from rest_framework.exceptions import ValidationError

        PaymentProvider.objects.get_or_create(
            slug='tariff_debt',
            defaults=dict(name='Тариф в долг', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.TariffDebtHandler')
        )
        debt_provider = PaymentProvider.objects.get(slug='tariff_debt')
        user = create_active_user(
            'debt_credit_disabled_user', tariff=self.trial, balance=Decimal('0'), credit_enabled=False,
        )

        with self.assertRaises(ValidationError):
            create_subscription_payment(user, self.paid_tariff, provider=debt_provider)

    def test_create_subscription_payment_rejects_trial_tariff_directly(self):
        """
        Защита от повторного назначения пробного тарифа должна жить в самой
        create_subscription_payment (единая точка входа), а не только в
        TariffViewSet.subscribe — иначе любой другой вызывающий код (сейчас
        или в будущем) мог бы обойти проверку и "откатить" владельца на
        пробный тариф второй раз в обход API-эндпоинта.
        """
        from rest_framework.exceptions import ValidationError

        user = create_active_user('trial_bypass_user', tariff=self.paid_tariff, balance=Decimal('1000'))
        with self.assertRaises(ValidationError):
            create_subscription_payment(user, self.trial)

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


class SubscriptionRenewalPlanSwitchTests(APITestCase):
    """
    Payment._activate_subscription — покупка тарифа ТОГО ЖЕ плана продлевает
    остаток срока; покупка тарифа ДРУГОГО плана остаток сжигает и считает
    новый срок от текущего момента (см. вопрос владельца про Базовый ->
    Бизнес — раньше остаток молча наследовался, это было похоже на дыру).
    """

    def setUp(self):
        self.basic_plan = TariffPlan.objects.create(
            name='__renewal_basic_plan__', max_hotels=5, max_units=50, max_services=50,
        )
        self.basic_1m = make_tariff('__renewal_basic_1m__', plan=self.basic_plan, duration_days=30, price=100)
        self.basic_6m = make_tariff('__renewal_basic_6m__', plan=self.basic_plan, duration_days=182, price=500)
        self.business_plan = TariffPlan.objects.create(
            name='__renewal_business_plan__', max_hotels=20, max_units=200, max_services=200,
        )
        self.business_1m = make_tariff('__renewal_business_1m__', plan=self.business_plan, duration_days=30, price=1000)

        PaymentProvider.objects.get_or_create(
            slug='balance',
            defaults=dict(name='Баланс', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.BalanceHandler')
        )

    def _make_active_user(self, tariff, days_remaining):
        user = create_active_user('renewal_user', tariff=tariff, balance=Decimal('100000'))
        user.subscription_expires_at = timezone.now() + timedelta(days=days_remaining)
        user.save(update_fields=['subscription_expires_at'])
        return user

    def test_same_plan_purchase_extends_remaining_days(self):
        user = self._make_active_user(self.basic_1m, days_remaining=20)
        expiry_before = user.subscription_expires_at

        payment = create_subscription_payment(user, self.basic_6m)
        self.assertEqual(payment.status, 'paid')

        user.refresh_from_db()
        self.assertEqual(user.tariff_id, self.basic_6m.id)
        expected = expiry_before + timedelta(days=182)
        self.assertLess(abs((user.subscription_expires_at - expected).total_seconds()), 5)

    def test_different_plan_purchase_discards_remaining_days(self):
        user = self._make_active_user(self.basic_1m, days_remaining=20)

        payment = create_subscription_payment(user, self.business_1m)
        self.assertEqual(payment.status, 'paid')

        user.refresh_from_db()
        self.assertEqual(user.tariff_id, self.business_1m.id)
        expected = timezone.now() + timedelta(days=30)
        self.assertLess(abs((user.subscription_expires_at - expected).total_seconds()), 5)

    def test_first_ever_purchase_with_no_prior_tariff_starts_fresh(self):
        """Нет текущей активной подписки вовсе — считать не от чего, обычный случай, а не 'другой план'."""
        from accounts.testing_utils import create_frozen_user
        user = create_frozen_user('renewal_frozen_user', balance=Decimal('100000'))

        payment = create_subscription_payment(user, self.basic_1m)
        self.assertEqual(payment.status, 'paid')

        user.refresh_from_db()
        self.assertEqual(user.tariff_id, self.basic_1m.id)
        expected = timezone.now() + timedelta(days=30)
        self.assertLess(abs((user.subscription_expires_at - expected).total_seconds()), 5)


class SubscriptionCommissionTests(APITestCase):
    """Комиссия (эквайринга и платформы) не должна применяться к оплате тарифа."""

    def setUp(self):
        self.trial = make_trial_tariff()
        self.paid_tariff = make_tariff('__test_commission_plan__', duration_days=30, price=1000)
        PaymentProvider.objects.get_or_create(
            slug='__test_commission_provider__',
            defaults=dict(name='Commission Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('10'), commission_fixed=Decimal('50'), handler_class='payments.handlers.TestPaymentHandler')
        )
        self.user = create_active_user('commission_user', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_subscription_payment_has_zero_commission_despite_provider_fees(self):
        resp = self.client.post(f'/api/v1/tariffs/{self.paid_tariff.id}/subscribe/')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(Decimal(resp.data['commission']), Decimal('0'))
        self.assertEqual(Decimal(resp.data['amount_after_commission']), Decimal(str(self.paid_tariff.price)))


class ManualPaymentNeverChargesPlatformCommissionTests(APITestCase):
    """
    payment_type=manual — платформа стоимость проживания вообще не касается,
    поэтому calculate_commission() для него всегда 0, даже при активной и
    ненулевой PlatformCommission у владельца (та используется только для
    расчёта отдельного сервисного сбора, см. get_booking_service_fee_amount).
    """

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking
        from payments.models import PlatformCommission

        self.trial = make_trial_tariff()
        self.owner = create_active_user('manual_commission_owner', tariff=self.trial)
        self.commission = PlatformCommission.objects.create(
            name='__test_manual_no_commission__', commission_percent=Decimal('10'),
            commission_fixed=Decimal('50'), is_active=True,
        )
        self.owner.platform_commission = self.commission
        self.owner.save()
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.booking = Booking.objects.create(
            unit=unit, is_manual=True, total_price=1000,
            check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )

    def test_manual_payment_commission_always_zero(self):
        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, amount=Decimal('500'),
            payment_type='manual', status='paid', customer_email='g@test.local',
        )
        payment.calculate_commission()
        payment.save()
        self.assertEqual(payment.commission, Decimal('0'))
        self.assertEqual(payment.amount_after_commission, Decimal('500'))


class MinBalanceTopUpTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        PaymentProvider.objects.get_or_create(
            slug='__test_min_topup_provider__',
            defaults=dict(name='Min Topup Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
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
        self.superuser = create_active_user('refund_superuser', tariff=self.trial, is_superuser=True)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_refund_provider__',
            defaults=dict(name='Refund Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)

    def _payment(self, **kwargs):
        defaults = dict(
            user=self.owner, provider=self.provider, amount=1000, payment_type='service_fee',
            status='paid', customer_email='guest@test.local',
        )
        defaults.update(kwargs)
        return Payment.objects.create(**defaults)

    def test_superuser_can_refund_service_fee_payment(self):
        """Реальный возврат сервисного сбора через провайдера — только суперпользователь/поддержка."""
        payment = self._payment()
        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'refunded')

    def test_owner_cannot_refund_service_fee_payment(self):
        """Владельцу недоступен реальный возврат сервисного сбора — это деньги платформы,
        не его; для владельца есть только request_refund (заявка в поддержку)."""
        payment = self._payment()
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 403, resp.data)

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')

    def test_owner_can_refund_manual_payment(self):
        """manual — деньги владельца, он управляет ими свободно, без ограничений."""
        payment = self._payment(payment_type='manual', provider=None)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')
        self.assertEqual(float(resp.data['refunded_amount']), 1000.0)
        self.assertIsNotNone(resp.data['refunded_at'])

    def test_owner_can_partially_refund_manual_payment(self):
        """Частичный возврат — статус остаётся paid, пока refunded_amount не покрыл amount целиком."""
        payment = self._payment(payment_type='manual', provider=None, amount=1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '400'})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'paid')
        self.assertEqual(float(resp.data['refunded_amount']), 400.0)

        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.refunded_amount, Decimal('400'))

    def test_owner_can_repeat_partial_refund_of_manual_payment(self):
        """Повторный частичный возврат донабирает остаток; при полном покрытии статус переходит в refunded."""
        payment = self._payment(payment_type='manual', provider=None, amount=1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '400'})
        self.assertEqual(resp.status_code, 200, resp.data)

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '600'})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')
        self.assertEqual(float(resp.data['refunded_amount']), 1000.0)

    def test_manual_refund_without_amount_returns_full_remainder(self):
        """amount не передан — возвращается весь ещё не возвращённый остаток, как и раньше."""
        payment = self._payment(payment_type='manual', provider=None, amount=1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '300'})
        self.assertEqual(resp.status_code, 200, resp.data)

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')
        self.assertEqual(float(resp.data['refunded_amount']), 1000.0)

    def test_manual_refund_amount_cannot_exceed_remaining(self):
        payment = self._payment(payment_type='manual', provider=None, amount=1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '400'})
        self.assertEqual(resp.status_code, 200, resp.data)

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '601'})
        self.assertEqual(resp.status_code, 400, resp.data)

        payment.refresh_from_db()
        self.assertEqual(payment.refunded_amount, Decimal('400'))

    def test_manual_refund_amount_must_be_positive(self):
        payment = self._payment(payment_type='manual', provider=None, amount=1000)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '0'})
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_service_fee_refund_ignores_partial_amount(self):
        """service_fee — частичный возврат не поддерживается, amount из тела игнорируется, возврат всегда полный."""
        payment = self._payment(amount=1000)
        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/', {'amount': '100'})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')
        self.assertEqual(float(resp.data['refunded_amount']), 1000.0)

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
        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )

        self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.balance, before)

    def test_refund_without_booking_is_full_amount(self):
        payment = self._payment(booking=None)
        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_amount']), 1000.0)

    def test_refund_ignores_cancellation_penalty_even_after_free_window(self):
        """Штраф за отмену тарифа (даже вне бесплатного окна) больше не влияет на возврат
        сервисного сбора — это деньги владельца, а не платформы, см. get_cancellation_preview."""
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
        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )

        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(float(resp.data['refund_penalty_amount']), 0.0)
        self.assertEqual(float(resp.data['refund_amount']), 3000.0)

    def test_stuck_refund_pending_payment_can_be_retried_via_action(self):
        from unittest.mock import patch

        payment = self._payment(amount=3000)
        payment.refresh_from_db()  # provider.commission_percent как Decimal, а не «сырой» int из setUp
        with patch('payments.handlers.get_handler') as mock_get_handler:
            mock_get_handler.return_value.refund_payment.return_value = {'success': False}
            payment.process_refund()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'refund_pending')

        self.client.credentials(
            HTTP_AUTHORIZATION=auth_header(self.superuser), HTTP_X_ACT_AS_USER=str(self.owner.id)
        )
        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')
        # Сумма возврата, посчитанная при первой (неудачной) попытке, не пересчитывается заново.
        self.assertEqual(float(resp.data['refund_amount']), 3000.0)


class RequestServiceFeeRefundTests(APITestCase):
    """
    POST /payments/{id}/request_refund/ — владелец оставляет заявку в
    поддержку на возврат сервисного сбора (сам возврат ему недоступен, см.
    RefundTests.test_owner_cannot_refund_service_fee_payment). Доступно
    только для уже отменённой брони.
    """

    def setUp(self):
        from accounts.testing_utils import create_manager_user
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking

        self.trial = make_trial_tariff()
        self.owner = create_active_user('req_refund_owner', tariff=self.trial)
        self.manager = create_manager_user(self.owner, 'req_refund_manager')
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_request_refund_provider__',
            defaults=dict(name='Request Refund Provider', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.booking = Booking.objects.create(
            unit=self.unit, check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, is_manual=True, total_price=1000, status='confirmed',
        )
        self.payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider, amount=100,
            payment_type='service_fee', status='paid', customer_email='guest@test.local',
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_rejected_while_booking_not_canceled(self):
        resp = self.client.post(f'/api/v1/payments/{self.payment.id}/request_refund/')
        self.assertEqual(resp.status_code, 400)
        self.payment.refresh_from_db()
        self.assertIsNone(self.payment.refund_requested_at)

    def test_succeeds_once_booking_canceled(self):
        from django.core import mail
        self.booking.status = 'canceled'
        self.booking.save(update_fields=['status'])

        resp = self.client.post(f'/api/v1/payments/{self.payment.id}/request_refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIsNotNone(resp.data['refund_requested_at'])
        # Заявка — не сам возврат, статус платежа не меняется.
        self.assertEqual(resp.data['status'], 'paid')

        self.payment.refresh_from_db()
        self.assertIsNotNone(self.payment.refund_requested_at)
        self.assertEqual(len(mail.outbox), 1)
        from core.constants import SUPPORT_EMAIL
        self.assertTrue(set(SUPPORT_EMAIL) & set(mail.outbox[0].to))

    def test_idempotent_does_not_resend_email(self):
        from django.core import mail
        self.booking.status = 'canceled'
        self.booking.save(update_fields=['status'])

        first = self.client.post(f'/api/v1/payments/{self.payment.id}/request_refund/')
        self.assertEqual(first.status_code, 200, first.data)
        first_requested_at = first.data['refund_requested_at']

        second = self.client.post(f'/api/v1/payments/{self.payment.id}/request_refund/')
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(second.data['refund_requested_at'], first_requested_at)
        self.assertEqual(len(mail.outbox), 1)  # не задвоилось

    def test_rejected_for_manual_payment(self):
        self.booking.status = 'canceled'
        self.booking.save(update_fields=['status'])
        manual_payment = Payment.objects.create(
            user=self.owner, booking=self.booking, amount=500, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        resp = self.client.post(f'/api/v1/payments/{manual_payment.id}/request_refund/')
        self.assertEqual(resp.status_code, 400)

    def test_manager_cannot_request_refund(self):
        self.booking.status = 'canceled'
        self.booking.save(update_fields=['status'])
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.manager))

        resp = self.client.post(f'/api/v1/payments/{self.payment.id}/request_refund/')
        self.assertEqual(resp.status_code, 403)


class BookingPaidAmountTests(APITestCase):
    """Booking.get_paid_amount()/get_amount_due() — сколько оплачено и сколько осталось."""

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking

        self.trial = make_trial_tariff()
        self.owner = create_active_user('paid_amount_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.booking = Booking.objects.create(
            unit=self.unit, is_manual=True, total_price=1000,
            check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )

    def test_zero_when_no_payments(self):
        self.assertEqual(self.booking.get_paid_amount(), Decimal('0'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('1000'))

    def test_partial_payment_leaves_remainder(self):
        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=400, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_paid_amount(), Decimal('400'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('600'))

    def test_pending_payments_do_not_count(self):
        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=400, payment_type='manual',
            status='pending', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_paid_amount(), Decimal('0'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('1000'))

    def test_fully_paid_leaves_zero_due(self):
        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=1000, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_amount_due(), Decimal('0'))

    def test_service_fee_payment_counts_toward_amount_due_separately_from_paid_amount(self):
        """Сервисный сбор — часть total_price, но отдельно от paid_amount (только manual);
        get_amount_due() всё равно учитывает обе части вместе."""
        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=150, payment_type='service_fee',
            status='paid', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_paid_amount(), Decimal('0'))  # paid_amount — только manual
        self.assertEqual(self.booking.get_service_fee_paid_amount(), Decimal('150'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('850'))  # 1000 - (0 + 150)

    def test_refunded_service_fee_does_not_count_toward_amount_due(self):
        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, amount=150, payment_type='service_fee',
            status='refunded', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_service_fee_paid_amount(), Decimal('0'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('1000'))

    def test_manual_payment_refund_reduces_paid_amount(self):
        """Возврат manual-платежа (например, заведённого по ошибке) — paid_amount брони
        пересчитывается сам, без отдельного кода (см. Payment.process_refund)."""
        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, amount=400, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        self.assertEqual(self.booking.get_paid_amount(), Decimal('400'))

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))
        resp = self.client.post(f'/api/v1/payments/{payment.id}/refund/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['status'], 'refunded')

        payment.refresh_from_db()
        self.assertEqual(payment.refunded_amount, Decimal('400'))
        self.assertEqual(self.booking.get_paid_amount(), Decimal('0'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('1000'))


class ManualBookingGuaranteePaymentTests(APITestCase):
    """record_manual_booking_payment(payment_type='deposit'/'full') — гарантия тарифа."""

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from accounts.testing_utils import make_rate_plan_with_price
        from bookings.models import Booking

        self.trial = make_trial_tariff()
        self.owner = create_active_user('manual_guarantee_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-03', 1000,
            guarantee_type='prepayment', guarantee_prepayment_type='percent',
            guarantee_prepayment_percent_base='total', guarantee_prepayment_percent=40,
        )
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, is_manual=True,
            check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )

    def test_deposit_uses_guarantee_amount(self):
        from payments.services import record_manual_booking_payment

        payment = record_manual_booking_payment(self.booking, payment_type='deposit')
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.amount, self.booking.total_price * Decimal('0.4'))

    def test_full_uses_total_price(self):
        from payments.services import record_manual_booking_payment

        payment = record_manual_booking_payment(self.booking, payment_type='full')
        self.assertEqual(payment.amount, self.booking.total_price)

    def test_deposit_rejected_without_guarantee(self):
        from rest_framework.exceptions import ValidationError
        from accounts.testing_utils import make_rate_plan_with_price
        from bookings.models import Booking
        from payments.services import record_manual_booking_payment

        plain_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-10-01', '2026-10-03', 1000)
        booking = Booking.objects.create(
            unit=self.unit, rate_plan=plain_plan, is_manual=True,
            check_in='2026-10-01', check_out='2026-10-03', guests_count=1,
        )
        with self.assertRaises(ValidationError):
            record_manual_booking_payment(booking, payment_type='deposit')


class BookingServiceFeePaymentTests(APITestCase):
    """
    create_booking_service_fee_payment()/get_booking_service_fee_amount() —
    единственный вид платежа, реально проходящий через наш эквайринг:
    сумма считается от PlatformCommission владельца, а не от тарифа брони.
    """

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking, Guest, BookingGuest
        from payments.models import PlatformCommission

        self.trial = make_trial_tariff()
        self.owner = create_active_user('service_fee_owner', tariff=self.trial)
        self.commission = PlatformCommission.objects.create(
            name='__test_service_fee_commission__', commission_percent=Decimal('10'),
            commission_fixed=Decimal('50'), is_active=True,
        )
        self.owner.platform_commission = self.commission
        self.owner.save()
        from accounts.testing_utils import make_rate_plan_with_price

        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-03', 500)
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=rate_plan, source='widget', total_price=Decimal('1000'),
            check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='guest@test.local', phone='+79990000000'
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_service_fee_provider__',
            defaults=dict(name='Service Fee Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
        )

    def test_fee_amount_computed_from_platform_commission(self):
        from payments.services import get_booking_service_fee_amount
        # 10% от 1000 + 50 фикс. = 150
        self.assertEqual(get_booking_service_fee_amount(self.owner, self.booking.total_price), Decimal('150'))

    def test_fee_zero_when_commission_inactive(self):
        from payments.services import get_booking_service_fee_amount
        self.commission.is_active = False
        self.commission.save()
        self.assertEqual(get_booking_service_fee_amount(self.owner, self.booking.total_price), Decimal('0'))

    def test_fee_zero_when_no_commission_assigned(self):
        from payments.services import get_booking_service_fee_amount
        self.owner.platform_commission = None
        self.owner.save()
        self.assertEqual(get_booking_service_fee_amount(self.owner, self.booking.total_price), Decimal('0'))

    def test_create_payment_charges_computed_fee(self):
        from payments.services import create_booking_service_fee_payment

        payment = create_booking_service_fee_payment(self.booking, provider=self.provider)
        self.assertEqual(payment.amount, Decimal('150'))
        self.assertEqual(payment.payment_type, 'service_fee')

    def test_repeat_call_returns_existing_unfinished_payment(self):
        from payments.services import create_booking_service_fee_payment

        first = create_booking_service_fee_payment(self.booking, provider=self.provider)
        second = create_booking_service_fee_payment(self.booking, provider=self.provider)
        self.assertEqual(first.id, second.id)

    def test_rejected_when_fee_not_required(self):
        from rest_framework.exceptions import ValidationError
        from payments.services import create_booking_service_fee_payment

        self.owner.platform_commission = None
        self.owner.save()
        with self.assertRaises(ValidationError):
            create_booking_service_fee_payment(self.booking, provider=self.provider)


class RecordAdditionalManualPaymentTests(APITestCase):
    """record_additional_manual_payment() — доплата остатка (deposit->full или бронь вовсе без оплаты)."""

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking

        self.trial = make_trial_tariff()
        self.owner = create_active_user('additional_payment_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.booking = Booking.objects.create(
            unit=self.unit, is_manual=True, total_price=1000,
            check_in='2026-09-01', check_out='2026-09-03', guests_count=1,
        )

    def test_defaults_to_full_remainder(self):
        from payments.services import record_additional_manual_payment

        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=400, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        payment = record_additional_manual_payment(self.booking)
        self.assertEqual(payment.amount, Decimal('600'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('0'))

    def test_partial_amount_leaves_remainder(self):
        from payments.services import record_additional_manual_payment

        payment = record_additional_manual_payment(self.booking, amount=Decimal('300'))
        self.assertEqual(payment.amount, Decimal('300'))
        self.assertEqual(self.booking.get_amount_due(), Decimal('700'))

    def test_amount_over_due_rejected(self):
        from rest_framework.exceptions import ValidationError
        from payments.services import record_additional_manual_payment

        with self.assertRaises(ValidationError):
            record_additional_manual_payment(self.booking, amount=Decimal('2000'))

    def test_already_fully_paid_rejected(self):
        from rest_framework.exceptions import ValidationError
        from payments.services import record_additional_manual_payment

        Payment.objects.create(
            user=self.owner, booking=self.booking, amount=1000, payment_type='manual',
            status='paid', customer_email='guest@test.local',
        )
        with self.assertRaises(ValidationError):
            record_additional_manual_payment(self.booking)


class ProcessRefundAcquiringFeeTests(APITestCase):
    """
    Payment.process_refund() — возврат сервисного сбора всегда на полную сумму:
    штраф за отмену тарифа и комиссия эквайринга (временно отключена, см.
    docstring метода) на возврат не влияют вовсе.
    """

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking
        from accounts.testing_utils import make_rate_plan_with_price

        self.trial = make_trial_tariff()
        self.owner = create_active_user('refund_fee_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(
            self.owner, self.unit, '2026-09-01', '2026-09-05', 1000,
            cancellation_penalty_type='fixed', cancellation_penalty_amount=0,
        )
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, source='widget',
            check_in='2026-09-01', check_out='2026-09-05', guests_count=1,
        )
        # Комиссия здесь заведомо ненулевая — проверяем, что это НЕ влияет на возврат.
        PaymentProvider.objects.get_or_create(
            slug='__test_refund_fee_provider__',
            defaults=dict(name='Refund Fee Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('2'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
        )
        self.provider = PaymentProvider.objects.get(slug='__test_refund_fee_provider__')

    def test_refund_is_full_amount_despite_nonzero_provider_commission(self):
        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=Decimal('4000'), payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        payment.process_refund()
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(payment.refund_penalty_amount, Decimal('0'))
        self.assertEqual(payment.refund_provider_fee_amount, Decimal('0'))
        self.assertEqual(payment.refund_amount, Decimal('4000'))

    def test_successful_handler_transitions_to_refunded(self):
        """TestPaymentHandler (handler_class='payments.handlers.TestPaymentHandler') всегда success=True — минуя refund_pending за один вызов."""
        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=Decimal('4000'), payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        payment.process_refund()
        self.assertEqual(payment.status, 'refunded')
        # refunded_amount/refunded_at должны проставляться и для service_fee, не только для manual —
        # иначе dashboard.revenue не может посчитать *_refunded_* по refunded_at (см. _revenue_breakdown).
        self.assertEqual(payment.refunded_amount, Decimal('4000'))
        self.assertIsNotNone(payment.refunded_at)

    def test_failed_handler_leaves_payment_in_refund_pending(self):
        """handler.refund_payment() вернул success=False — статус остаётся refund_pending, не refunded."""
        from unittest.mock import patch

        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=Decimal('4000'), payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        with patch('payments.handlers.get_handler') as mock_get_handler:
            mock_get_handler.return_value.refund_payment.return_value = {'success': False}
            payment.process_refund()

        self.assertEqual(payment.status, 'refund_pending')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'refund_pending')
        # Суммы возврата уже посчитаны и сохранены — не ждут повторной инициации.
        self.assertEqual(payment.refund_amount, Decimal('4000'))

    def test_handler_exception_does_not_propagate_leaves_refund_pending(self):
        """Сетевой сбой/исключение при обращении к обработчику — платёж остаётся refund_pending,
        process_refund() не роняет вызывающий код (например cancel_booking())."""
        from unittest.mock import patch

        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=Decimal('4000'), payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        # process_refund() перехватывает исключение через logger.exception (payments/models.py) —
        # без assertLogs traceback летит в stderr через "last resort handler" (LOGGING в settings.py
        # не настроен) и засоряет вывод прогона тестов, выглядя как настоящий сбой.
        with patch('payments.handlers.get_handler') as mock_get_handler, \
                self.assertLogs('payments.models', level='ERROR') as logs:
            mock_get_handler.return_value.refund_payment.side_effect = ConnectionError('timeout')
            payment.process_refund()  # не должно поднять исключение

        self.assertIn('Не удалось выполнить возврат платежа', logs.output[0])
        self.assertEqual(payment.status, 'refund_pending')
        self.assertEqual(payment.refund_amount, Decimal('4000'))

    def test_retry_reuses_stored_amounts(self):
        """Повторный вызов на уже refund_pending платеже не пересчитывает суммы заново."""
        from unittest.mock import patch

        payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=Decimal('4000'), payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        with patch('payments.handlers.get_handler') as mock_get_handler:
            mock_get_handler.return_value.refund_payment.return_value = {'success': False}
            payment.process_refund()
        self.assertEqual(payment.refund_amount, Decimal('4000'))

        payment.process_refund()
        self.assertEqual(payment.status, 'refunded')
        self.assertEqual(payment.refund_amount, Decimal('4000'))


class PaymentCreateSerializerRestrictedToBalanceAndSubscriptionTests(APITestCase):
    """
    POST /api/v1/payments/ больше не умеет платить за бронь вообще — ни
    deposit/full (эти платёжные типы упразднены целиком), ни service_fee
    (создаётся только автоматически при бронировании через виджет), ни
    manual (фиксируется только через POST /bookings/{id}/record_manual_payment/).
    Через этот эндпоинт доступны только пополнение баланса и оплата подписки.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('payment_create_restricted_owner', tariff=self.trial)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_service_fee_payment_type_rejected(self):
        resp = self.client.post('/api/v1/payments/', data={
            'payment_type': 'service_fee', 'amount': '150', 'customer_email': 'g@test.local',
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_manual_payment_type_rejected(self):
        resp = self.client.post('/api/v1/payments/', data={
            'payment_type': 'manual', 'amount': '1000', 'customer_email': 'g@test.local',
        }, format='json')
        self.assertEqual(resp.status_code, 400)


class PaymentDirectMutationDisabledTests(APITestCase):
    """
    PUT/PATCH/DELETE /api/v1/payments/{id}/ не подключены (PaymentViewSet
    больше не ModelViewSet) — изменение платежа доступно только через
    retry/cancel/refund/request_refund, которые несут нужную бизнес-логику.
    """

    def setUp(self):
        self.trial = make_trial_tariff()
        self.owner = create_active_user('payment_no_direct_mutation_owner', tariff=self.trial)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_no_mutation_provider__',
            defaults=dict(name='No Mutation Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'),
                          handler_class='payments.handlers.TestPaymentHandler')
        )
        self.payment = Payment.objects.create(
            user=self.owner, provider=self.provider, amount=100, payment_type='balance',
            status='paid', customer_email=self.owner.email,
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.owner))

    def test_patch_not_allowed(self):
        resp = self.client.patch(f'/api/v1/payments/{self.payment.id}/', data={'status': 'paid'}, format='json')
        self.assertEqual(resp.status_code, 405)

    def test_put_not_allowed(self):
        resp = self.client.put(f'/api/v1/payments/{self.payment.id}/', data={'status': 'paid'}, format='json')
        self.assertEqual(resp.status_code, 405)

    def test_delete_not_allowed(self):
        resp = self.client.delete(f'/api/v1/payments/{self.payment.id}/')
        self.assertEqual(resp.status_code, 405)


class PaymentExportTests(APITestCase):
    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('payment_export_user', tariff=self.trial)
        self.provider, _ = PaymentProvider.objects.get_or_create(
            slug='__test_export_provider__',
            defaults=dict(name='Export Test Provider', config={}, is_active=True, is_default=True,
                          commission_percent=Decimal('0'), commission_fixed=Decimal('0'), handler_class='payments.handlers.TestPaymentHandler')
        )
        Payment.objects.create(
            user=self.user, provider=self.provider, amount=100, payment_type='balance',
            status='paid', customer_email=self.user.email,
        )
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def test_export_returns_csv(self):
        resp = self.client.get('/api/v1/payments/export/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/csv')
        content = b''.join(resp.streaming_content) if resp.streaming else resp.content
        self.assertIn(str(self.user).encode('utf-8'), content)

    def test_export_includes_refund_data(self):
        """CSV должен показывать возврат (сумму/дату), а не только исходный платёж — иначе
        по выгрузке нельзя понять, что деньги вернули (см. process_refund)."""
        from bookings.models import Booking, Guest
        from hotels.models import Hotel
        from units.models import Unit
        from accounts.testing_utils import make_rate_plan_with_price

        hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        rate_plan = make_rate_plan_with_price(self.user, unit, '2026-09-01', '2026-09-05', 1000)
        booking = Booking.objects.create(
            unit=unit, rate_plan=rate_plan, check_in='2026-09-01', check_out='2026-09-03', guests_count=1
        )
        payment = Payment.objects.create(
            user=self.user, booking=booking, provider=self.provider, amount=Decimal('4000'),
            payment_type='service_fee', status='paid', customer_email='g@test.local',
        )
        payment.process_refund()
        payment.refresh_from_db()

        resp = self.client.get('/api/v1/payments/export/')
        self.assertEqual(resp.status_code, 200)
        content = (b''.join(resp.streaming_content) if resp.streaming else resp.content).decode('utf-8-sig')
        rows = content.splitlines()
        header = rows[0].split(',')
        row = next(r for r in rows if str(payment.id) in r.split(',')[:1])
        values = dict(zip(header, row.split(',')))
        self.assertEqual(values['Возвращено'], '4000.00')
        self.assertNotEqual(values['Дата возврата'], '')
        self.assertEqual(values['Бронь'], booking.booking_number)


class WebhookFailureAutoCancelsAwaitingPaymentBookingTests(APITestCase):
    """
    Вебхук провайдера status=failed/canceled — если бронь ещё awaiting_payment
    (ждала именно этого платежа), она отменяется автоматически, не дожидаясь
    expire_unpaid_bookings по таймауту.
    """

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from bookings.models import Booking, Guest, BookingGuest
        from accounts.testing_utils import make_rate_plan_with_price

        self.trial = make_trial_tariff()
        self.owner = create_active_user('webhook_fail_owner', tariff=self.trial)
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)
        self.rate_plan = make_rate_plan_with_price(self.owner, self.unit, '2026-09-01', '2026-09-05', 1000)
        self.provider = PaymentProvider.objects.create(
            name='Webhook Fail Provider', slug='__test_webhook_fail_provider__', is_active=True,
            handler_class='payments.handlers.TestPaymentHandler',
        )
        self.booking = Booking.objects.create(
            unit=self.unit, rate_plan=self.rate_plan, check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, total_price=1000, status='awaiting_payment',
        )
        guest = Guest.objects.create(
            created_by=self.owner, first_name='A', last_name='B', email='webhook_fail@test.local', phone='+79990000000'
        )
        BookingGuest.objects.create(booking=self.booking, guest=guest, is_main=True)
        self.payment = Payment.objects.create(
            user=self.owner, booking=self.booking, provider=self.provider,
            amount=400, payment_type='service_fee', status='pending',
            external_id='ext_webhook_fail_1', customer_email='webhook_fail@test.local',
        )

    def _send_webhook(self, status):
        """
        Эти тесты — про диспетчеризацию самого payment_webhook()/
        apply_payment_status_update() (парсинг статуса, поиск платежа,
        отмена брони), а не про конкретный обработчик провайдера — поэтому
        get_handler() подменяется моком с рабочим process_webhook, а не
        полагается на реальный TestPaymentHandler (у него process_webhook
        безусловно недоступен, см. security-фикс 2026-08-11).
        """
        from unittest.mock import patch
        with patch('payments.webhooks.get_handler') as mock_get_handler:
            mock_get_handler.return_value.process_webhook.return_value = {
                'external_id': self.payment.external_id, 'status': status,
            }
            return self.client.post(f'/api/payments/webhook/{self.provider.slug}/')

    def test_failed_payment_cancels_awaiting_booking(self):
        from django.core import mail

        resp = self._send_webhook('failed')
        self.assertEqual(resp.status_code, 200)

        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(self.payment.status, 'failed')
        self.assertEqual(self.booking.status, 'canceled')
        self.assertEqual(self.booking.cancellation_reason, 'payment_failed')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('не прош', mail.outbox[0].subject.lower())

    def test_canceled_payment_cancels_awaiting_booking(self):
        resp = self._send_webhook('canceled')
        self.assertEqual(resp.status_code, 200)

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'canceled')
        self.assertEqual(self.booking.cancellation_reason, 'payment_failed')

    def test_failed_payment_does_not_touch_already_confirmed_booking(self):
        """Бронь уже подтвердилась (другим платежом/вручную для guarantee=none) — не трогаем."""
        self.booking.status = 'confirmed'
        self.booking.save()

        resp = self._send_webhook('failed')
        self.assertEqual(resp.status_code, 200)

        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, 'confirmed')
        self.assertIsNone(self.booking.cancellation_reason)


class ManualBookingServiceFeeDebtTests(APITestCase):
    """
    Unit-тесты самой accrue_manual_booking_service_fee_debt() — долг по
    сервисному сбору с ручных броней (только если у комиссии владельца
    включён charge_service_fee_debt_for_manual_bookings). Функция сама по
    себе не завязана на статус брони — КОГДА её вызывать (только при
    завершении, не при создании) проверяется отдельно интеграционными
    тестами в bookings.tests.CompletedBookingServiceFeeDebtAndLockTests.
    """

    def setUp(self):
        from hotels.models import Hotel
        from units.models import Unit
        from payments.models import PlatformCommission

        self.trial = make_trial_tariff()
        self.owner = create_active_user('debt_manual_owner', tariff=self.trial, credit_enabled=True)
        self.commission = PlatformCommission.objects.create(
            name='__test_manual_debt_commission__', commission_percent=Decimal('10'),
            commission_fixed=Decimal('0'), is_active=True,
            charge_service_fee_debt_for_manual_bookings=True,
        )
        self.owner.platform_commission = self.commission
        self.owner.save()
        hotel = Hotel.objects.create(user=self.owner, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=hotel, name='R', adult_capacity=2)

    def _make_booking(self, total_price=Decimal('1000')):
        from bookings.models import Booking
        return Booking.objects.create(
            unit=self.unit, check_in='2026-09-01', check_out='2026-09-03',
            guests_count=1, is_manual=True, total_price=total_price, status='pending', source='owner',
        )

    def test_accrues_debt_when_flag_enabled(self):
        from payments.services import accrue_manual_booking_service_fee_debt
        from payments.models import ServiceFeeDebt

        booking = self._make_booking()
        debt = accrue_manual_booking_service_fee_debt(booking)
        self.assertIsNotNone(debt)
        self.assertEqual(debt.amount, Decimal('100'))  # 10% от 1000
        self.assertEqual(ServiceFeeDebt.objects.filter(owner=self.owner, booking=booking).count(), 1)

    def test_no_debt_when_flag_disabled(self):
        from payments.services import accrue_manual_booking_service_fee_debt
        from payments.models import ServiceFeeDebt

        self.commission.charge_service_fee_debt_for_manual_bookings = False
        self.commission.save()
        booking = self._make_booking()
        debt = accrue_manual_booking_service_fee_debt(booking)
        self.assertIsNone(debt)
        self.assertFalse(ServiceFeeDebt.objects.filter(booking=booking).exists())

    def test_no_debt_when_credit_disabled_even_if_commission_flag_enabled(self):
        """credit_enabled — эталон правды: комиссия разрешает, но кредит у владельца выключен — не начисляем."""
        from payments.services import accrue_manual_booking_service_fee_debt
        from payments.models import ServiceFeeDebt

        self.owner.credit_enabled = False
        self.owner.save()
        booking = self._make_booking()
        debt = accrue_manual_booking_service_fee_debt(booking)
        self.assertIsNone(debt)
        self.assertFalse(ServiceFeeDebt.objects.filter(booking=booking).exists())


class DebtSettlementTests(APITestCase):
    """compute_debt_settlement_preview/apply_debt_settlement — погашение обоих реестров долга сразу, бонус."""

    def setUp(self):
        from payments.models import TariffDebt, ServiceFeeDebt

        self.business_plan = TariffPlan.objects.create(
            name='__test_debt_business_plan__', max_hotels=1, max_units=1, max_services=1,
            monthly_service_fee_bonus_threshold=Decimal('1000'),
        )
        self.tariff = Tariff.objects.create(
            plan=self.business_plan, name='__test_debt_business__', price=Decimal('300'), duration_days=30
        )
        self.owner = create_active_user('debt_settle_owner', tariff=self.tariff, balance=Decimal('0'))
        self.month = timezone.now().date().replace(day=1)
        self.tariff_debt = TariffDebt.objects.create(
            owner=self.owner, tariff=self.tariff, amount=Decimal('200'), month=self.month
        )
        self.fee_debt = ServiceFeeDebt.objects.create(owner=self.owner, amount=Decimal('900'), month=self.month)

    def test_preview_before_threshold_has_no_bonus(self):
        from payments.services import compute_debt_settlement_preview

        preview = compute_debt_settlement_preview(self.owner)
        self.assertEqual(preview['tariff_total'], Decimal('200'))
        self.assertEqual(preview['fee_total'], Decimal('900'))
        self.assertEqual(preview['bonus_total'], Decimal('0'))
        self.assertEqual(preview['payable_amount'], Decimal('1100'))

    def test_bonus_applies_once_threshold_reached(self):
        from payments.services import compute_debt_settlement_preview, apply_debt_settlement
        from payments.models import ServiceFeeDebt, ServiceFeeDebtMonthlyBonus

        ServiceFeeDebt.objects.create(owner=self.owner, amount=Decimal('200'), month=self.month)
        preview = compute_debt_settlement_preview(self.owner)
        self.assertEqual(preview['bonus_total'], self.tariff.price)  # min(price, месячный долг в выборке)

        settlement = apply_debt_settlement(self.owner, settled_via='superuser_paid', settled_by=self.owner)
        self.assertEqual(settlement.bonus_amount, self.tariff.price)
        self.assertTrue(ServiceFeeDebtMonthlyBonus.objects.filter(owner=self.owner, month=self.month).exists())

    def test_bonus_not_granted_twice_same_month(self):
        from payments.services import apply_debt_settlement
        from payments.models import ServiceFeeDebt, ServiceFeeDebtMonthlyBonus

        ServiceFeeDebt.objects.create(owner=self.owner, amount=Decimal('200'), month=self.month)
        apply_debt_settlement(
            self.owner, service_fee_debt_ids=[self.fee_debt.id], settled_via='superuser_paid', settled_by=self.owner
        )
        self.assertEqual(ServiceFeeDebtMonthlyBonus.objects.filter(owner=self.owner, month=self.month).count(), 1)

        second = apply_debt_settlement(self.owner, settled_via='superuser_paid', settled_by=self.owner)
        self.assertEqual(second.bonus_amount, Decimal('0'))
        self.assertEqual(ServiceFeeDebtMonthlyBonus.objects.filter(owner=self.owner, month=self.month).count(), 1)

    def test_settle_via_balance_when_sufficient(self):
        from payments.services import create_debt_settlement_payment, get_total_outstanding_debt
        from accounts.models import Transaction

        PaymentProvider.objects.get_or_create(
            slug='balance',
            defaults=dict(name='Баланс', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.BalanceHandler')
        )
        Transaction.objects.create(user=self.owner, amount=Decimal('1100'), transaction_type='deposit')
        self.owner.refresh_from_db()

        payment = create_debt_settlement_payment(self.owner)
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.provider.slug, 'balance')
        self.assertEqual(get_total_outstanding_debt(self.owner), Decimal('0'))

    def test_settle_hybrid_balance_plus_provider(self):
        from payments.services import create_debt_settlement_payment, get_total_outstanding_debt
        from accounts.models import Transaction

        gateway, _ = PaymentProvider.objects.get_or_create(
            slug='__test_debt_gateway__',
            defaults=dict(name='Debt Gateway', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        Transaction.objects.create(user=self.owner, amount=Decimal('300'), transaction_type='deposit')
        self.owner.refresh_from_db()

        payment = create_debt_settlement_payment(self.owner)
        self.assertEqual(payment.status, 'pending')
        self.assertEqual(payment.provider_id, gateway.id)
        self.assertEqual(payment.amount, Decimal('800'))  # 1100 - 300 с баланса
        self.assertEqual(payment.metadata.get('from_balance'), '300.00')

        payment.mark_as_paid()
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.balance, Decimal('0'))
        self.assertEqual(get_total_outstanding_debt(self.owner), Decimal('0'))

    def test_superuser_writeoff_vs_paid_are_tracked_separately(self):
        from payments.services import apply_debt_settlement

        settlement = apply_debt_settlement(
            self.owner, tariff_debt_ids=[self.tariff_debt.id], settled_via='superuser_writeoff', settled_by=self.owner
        )
        self.assertEqual(settlement.settled_via, 'superuser_writeoff')
        self.assertIsNone(settlement.payment)


class TariffAddonTests(APITestCase):
    """
    Доп. услуги тарифов: доступность по плану (TariffPlan.addons), цена по
    конкретному сроку (TariffAddonPrice), долг при включении на уже
    действующем тарифе, защита от накрутки при отключении в тот же день.
    """

    def setUp(self):
        from accounts.models import TariffAddon, TariffAddonPrice

        self.plan = TariffPlan.objects.create(name='__test_addon_plan__', max_hotels=1, max_units=1, max_services=1)
        self.tariff_1m = Tariff.objects.create(
            plan=self.plan, name='__test_addon_tariff_1m__', price=Decimal('500'), duration_days=30
        )
        self.tariff_6m = Tariff.objects.create(
            plan=self.plan, name='__test_addon_tariff_6m__', price=Decimal('2500'), duration_days=182
        )
        self.addon = TariffAddon.objects.create(name='__test_addon__')
        self.plan.addons.add(self.addon)
        TariffAddonPrice.objects.create(tariff=self.tariff_1m, addon=self.addon, price=Decimal('100'))
        TariffAddonPrice.objects.create(tariff=self.tariff_6m, addon=self.addon, price=Decimal('80'))
        self.owner = create_active_user(
            'addon_owner', tariff=self.tariff_1m, balance=Decimal('0'), credit_enabled=True,
        )

    def test_price_differs_by_tariff_duration(self):
        from accounts.models import TariffAddonPrice

        self.assertEqual(TariffAddonPrice.objects.get(tariff=self.tariff_1m, addon=self.addon).price, Decimal('100'))
        self.assertEqual(TariffAddonPrice.objects.get(tariff=self.tariff_6m, addon=self.addon).price, Decimal('80'))

    def test_activate_accrues_debt_included_in_addon_total(self):
        from payments.services import activate_tariff_addon, get_owner_addon_total

        user_addon = activate_tariff_addon(self.owner, self.addon)
        self.assertEqual(user_addon.debt.amount, Decimal('100'))
        self.assertEqual(get_owner_addon_total(self.owner), Decimal('100'))

    def test_deactivate_same_day_voids_debt(self):
        from payments.services import activate_tariff_addon, deactivate_tariff_addon
        from payments.models import TariffDebt

        user_addon = activate_tariff_addon(self.owner, self.addon)
        debt_id = user_addon.debt_id
        outcome, amount = deactivate_tariff_addon(user_addon)
        self.assertEqual(outcome, 'voided')
        self.assertEqual(amount, Decimal('100'))
        self.assertFalse(TariffDebt.objects.filter(id=debt_id).exists())

    def test_deactivate_later_day_retains_debt(self):
        from payments.services import activate_tariff_addon, deactivate_tariff_addon
        from payments.models import TariffDebt

        user_addon = activate_tariff_addon(self.owner, self.addon)
        user_addon.activated_at = timezone.now() - timedelta(days=1)
        user_addon.save(update_fields=['activated_at'])
        outcome, amount = deactivate_tariff_addon(user_addon)
        self.assertEqual(outcome, 'retained')
        self.assertTrue(TariffDebt.objects.filter(id=user_addon.debt_id).exists())

    def test_addon_price_included_in_subscription_amount(self):
        from payments.services import activate_tariff_addon, create_subscription_payment

        activate_tariff_addon(self.owner, self.addon)
        gateway, _ = PaymentProvider.objects.get_or_create(
            slug='__test_addon_gateway__',
            defaults=dict(name='Addon Gateway', config={}, is_active=True, is_default=True,
                          commission_percent=0, commission_fixed=0, handler_class='payments.handlers.TestPaymentHandler')
        )
        payment = create_subscription_payment(self.owner, self.tariff_1m, provider=gateway)
        self.assertEqual(payment.amount, self.tariff_1m.price + Decimal('100'))

    def test_activate_in_debt_rejected_when_credit_disabled(self):
        from rest_framework.exceptions import ValidationError
        from payments.services import activate_tariff_addon

        self.owner.credit_enabled = False
        self.owner.save()
        with self.assertRaises(ValidationError):
            activate_tariff_addon(self.owner, self.addon)

    def test_activate_with_payment_works_regardless_of_credit(self):
        """
        create_addon_activation_payment — единственный способ, когда
        credit_enabled=False, и просто альтернатива activate_tariff_addon,
        когда включён. Здесь баланс покрывает цену полностью — активация
        сразу, без долга.
        """
        from payments.services import create_addon_activation_payment
        from accounts.models import Transaction, UserTariffAddon

        PaymentProvider.objects.get_or_create(
            slug='balance',
            defaults=dict(name='Баланс', config={}, is_active=True, is_default=False,
                          commission_percent=0, commission_fixed=0,
                          handler_class='payments.handlers.BalanceHandler')
        )
        self.owner.credit_enabled = False
        self.owner.save()
        Transaction.objects.create(user=self.owner, amount=Decimal('100'), transaction_type='deposit')
        self.owner.refresh_from_db()

        payment = create_addon_activation_payment(self.owner, self.addon)
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.provider.slug, 'balance')

        self.owner.refresh_from_db()
        self.assertEqual(self.owner.balance, Decimal('0'))
        user_addon = UserTariffAddon.objects.get(owner=self.owner, addon=self.addon)
        self.assertTrue(user_addon.is_active)
        self.assertIsNone(user_addon.debt)  # оплачено сразу, без долга
