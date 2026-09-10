from decimal import Decimal
from django.core.management.base import BaseCommand
from accounts.models import Tariff, TariffPlan, User, Transaction, TariffAddon, TariffAddonPrice
from hotels.models import Hotel
from units.models import Unit, UnitCategory, UnitService
from rateplans.models import RatePlan, RatePlanUnit, RatePlanPeriod
from services.models import Service
from bookings.models import Guest, Booking, BookingGuest, BookingService
from payments.models import PaymentProvider, Payment, PlatformCommission
from sales_channels.models import SalesChannel
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import date, datetime, timedelta

User = get_user_model()


class Command(BaseCommand):
    help = 'Seed all initial data for the application'

    def handle(self, *args, **options):
        self.stdout.write(self.style.WARNING('Seeding all data...'))

        # 1. Создаём тарифы
        self.seed_tariffs()

        # 2. Создаём платёжных провайдеров
        self.seed_payment_providers()

        # 2.1. Создаём справочник каналов продаж
        self.seed_sales_channels()

        # 3. Создаём суперпользователя (если его нет)
        self.seed_superuser()

        # 4. Создаём комиссии платформы для пользователей
        self.seed_platform_commissions()

        # 4.1. Доп. услуги тарифов (каталог + цены на паре тарифов)
        self.seed_tariff_addons()

        # 5. Создаём двух тестовых пользователей с отелями и апартаментами
        self.seed_test_user_1()
        self.seed_test_user_2()

        # 6. Создаём тестовые платежи
        self.seed_test_payments()

        # 7. Несколько броней с оплаченным сервисным сбором на каждый месяц
        # до конца года — для помесячной статистики (дашборд/список платежей)
        self.seed_monthly_service_fee_bookings()

        # 8. Демо-история долга (тарифного и по сервисному сбору) — погашенный/
        # списанный/непогашенный/сторнированный, для проверки UI погашения долга
        self.seed_debt_demo_data()

        self.stdout.write(self.style.SUCCESS('All data seeded successfully!'))

    def seed_tariffs(self):
        """Создание планов тарифов (общие лимиты — TariffPlan) и вариантов по срокам (Tariff)."""
        plans_data = {
            'trial': {
                'name': 'Пробный',
                'description': 'Пробный период на 7 дней',
                'max_hotels': 1, 'max_units': 10, 'max_services': 20,
                'max_managers': 0, 'max_sales_channels': 0, 'max_widgets': 3, 'max_email_templates': 2,
                'max_rate_plans': 5,
                'is_trial': True,
            },
            'basic': {
                'name': 'Базовый',
                'description': 'Для небольших отелей',
                'max_hotels': 5, 'max_units': 50, 'max_services': 100,
                'max_managers': 3, 'max_sales_channels': 1, 'max_widgets': 5, 'max_email_templates': 5,
                'max_rate_plans': 20,
                'is_recommended': True,
            },
            'business': {
                'name': 'Бизнес',
                'description': 'Для крупных сетей отелей',
                'max_hotels': 20, 'max_units': 200, 'max_services': 500,
                'max_managers': 10, 'max_sales_channels': 3, 'max_widgets': 10, 'max_email_templates': 10,
                'max_rate_plans': 100,
                # Бонус-скидка за крупный объём сервисного сбора — задано только
                # у Бизнес-плана, чтобы механику можно было проверить руками на
                # деве; Пробный/Базовый — без бонуса (monthly_service_fee_bonus_threshold=None).
                'monthly_service_fee_bonus_threshold': Decimal('5000'),
            },
        }

        plans = {}
        for key, plan_data in plans_data.items():
            plan, created = TariffPlan.objects.get_or_create(name=plan_data['name'], defaults=plan_data)
            plans[key] = plan
            if created:
                self.stdout.write(self.style.SUCCESS(f'  TariffPlan created: {plan.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'  TariffPlan already exists: {plan.name}'))

        tariffs_data = [
            {
                'plan': 'trial', 'name': 'Пробный', 'description': 'Пробный период на 7 дней',
                'price': 0, 'duration_days': 7, 'is_for_all': True, 'is_active': True,
            },
            {
                'plan': 'basic', 'name': 'Базовый 1 месяц',
                'price': 499, 'duration_days': 30, 'is_active': True,
            },
            {
                'plan': 'basic', 'name': 'Базовый 6 месяцев', 'description': 'Скидка за полугодовую оплату',
                'price': 2695, 'duration_days': 182, 'is_active': True,
            },
            {
                'plan': 'basic', 'name': 'Базовый 12 месяцев', 'description': 'Скидка за годовую оплату',
                'price': 4790, 'duration_days': 365, 'is_active': True,
            },
            {
                'plan': 'business', 'name': 'Бизнес 1 месяц',
                'price': 1499, 'duration_days': 30, 'is_active': True,
            },
            {
                'plan': 'business', 'name': 'Бизнес 6 месяцев', 'description': 'Скидка за полугодовую оплату',
                'price': 8095, 'duration_days': 182, 'is_active': True,
            },
            {
                'plan': 'business', 'name': 'Бизнес 12 месяцев', 'description': 'Скидка за годовую оплату',
                'price': 14390, 'duration_days': 365, 'is_active': True,
            },
        ]

        created_count = 0
        for tariff_data in tariffs_data:
            tariff_data = dict(tariff_data)
            tariff_data['plan'] = plans[tariff_data['plan']]
            tariff, created = Tariff.objects.get_or_create(name=tariff_data['name'], defaults=tariff_data)
            if created:
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f'  Tariff created: {tariff.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'  Tariff already exists: {tariff.name}'))

        self.stdout.write(self.style.SUCCESS(f'  {created_count} tariffs created'))

    def seed_tariff_addons(self):
        """
        Каталог доп. услуг тарифов + доступность по плану (TariffPlan.addons)
        + цена по конкретному сроку (TariffAddonPrice) — специально разная
        для 1-месячного и 6/12-месячного вариантов одного плана, чтобы
        механика "цена зависит от срока" была видна и на деве.
        """
        addons_data = [
            {'name': 'Приоритетная поддержка', 'description': 'Ответ в течение часа вместо суток'},
            {'name': 'SMS-уведомления гостям', 'description': 'Автоматические SMS о статусе брони'},
        ]
        addons = {}
        for data in addons_data:
            addon, created = TariffAddon.objects.get_or_create(name=data['name'], defaults=data)
            addons[data['name']] = addon
            if created:
                self.stdout.write(self.style.SUCCESS(f'  TariffAddon created: {addon.name}'))

        basic_plan = TariffPlan.objects.filter(name='Базовый').first()
        business_plan = TariffPlan.objects.filter(name='Бизнес').first()
        if basic_plan:
            basic_plan.addons.add(addons['Приоритетная поддержка'], addons['SMS-уведомления гостям'])
        if business_plan:
            business_plan.addons.add(addons['Приоритетная поддержка'], addons['SMS-уведомления гостям'])

        prices = [
            ('Базовый 1 месяц', 'Приоритетная поддержка', Decimal('300')),
            ('Базовый 6 месяцев', 'Приоритетная поддержка', Decimal('250')),
            ('Базовый 12 месяцев', 'Приоритетная поддержка', Decimal('200')),
            ('Базовый 1 месяц', 'SMS-уведомления гостям', Decimal('150')),
            ('Бизнес 1 месяц', 'Приоритетная поддержка', Decimal('500')),
            ('Бизнес 1 месяц', 'SMS-уведомления гостям', Decimal('250')),
        ]
        created_count = 0
        for tariff_name, addon_name, price in prices:
            tariff = Tariff.objects.filter(name=tariff_name).first()
            if not tariff:
                continue
            _, created = TariffAddonPrice.objects.get_or_create(
                tariff=tariff, addon=addons[addon_name], defaults={'price': price}
            )
            if created:
                created_count += 1
        self.stdout.write(self.style.SUCCESS(f'  {created_count} tariff addon prices created'))

    def seed_payment_providers(self):
        """
        Создание платёжных провайдеров. Раньше здесь были ещё Stripe/YooKassa
        с handler_class, ссылающимся на несуществующие классы — get_handler()
        тогда молча откатывался на незащищённую тестовую заглушку для любого
        провайдера без реально существующего обработчика (см. security-фикс
        2026-08-11 в payments/handlers.py). Убраны, пока не появится реальная
        интеграция — держать в сидах провайдера, платежи через который были
        бы приняты через дыру в безопасности, хуже, чем не держать вовсе.
        """
        providers_data = [
            {
                'name': 'Т-Банк',
                'is_active': True,
                'is_default': True,
                'slug': 'tinkoff',
                'commission_percent': 2.5,
                'commission_fixed': 0,
                'config': {
                    'terminal_key': 'TinkoffTerminal',
                    'api_url': 'https://securepay.tinkoff.ru/v2/',
                },
                # Реальной интеграции с Т-Банком ещё нет — явно привязан к
                # тестовой заглушке (эмулирует хостинг-страницу провайдера,
                # см. payments.views_public.TestPaymentPageView), а не к
                # несуществующему классу. Когда появится реальная интеграция —
                # заменить на payments.handlers.TinkoffHandler (класс с
                # реальной проверкой подписи вебхука).
                'handler_class': 'payments.handlers.TestPaymentHandler',
            },
            {
                'name': 'Баланс',
                'is_active': True,
                'is_default': False,
                'slug': 'balance',
                'commission_percent': 0,
                'commission_fixed': 0,
                'config': {},
                'handler_class': 'payments.handlers.BalanceHandler'
            },
            {
                'name': 'Тариф в долг',
                'is_active': True,
                'is_default': False,
                'slug': 'tariff_debt',
                'commission_percent': 0,
                'commission_fixed': 0,
                'config': {},
                'handler_class': 'payments.handlers.TariffDebtHandler'
            },
        ]

        created_count = 0
        for provider_data in providers_data:
            provider, created = PaymentProvider.objects.get_or_create(
                name=provider_data['name'],
                defaults=provider_data
            )
            if created:
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f'  PaymentProvider created: {provider.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'  PaymentProvider already exists: {provider.name}'))

        self.stdout.write(self.style.SUCCESS(f'  {created_count} payment providers created'))

    def seed_sales_channels(self):
        """
        Справочник каналов продаж — реальных интеграций пока нет ни у одного
        (кроме тестового), но список должен показывать все возможные каналы,
        а не только уже реализованные, чтобы фронт мог строить пикер каналов
        заранее. is_active=True у всех — именно "показан в списке", а не
        "интеграция готова"; при пустом handler_class get_handler()
        (sales_channels/handlers.py) сам подставляет TestChannelHandler-заглушку.
        """
        channels_data = [
            {'name': 'Яндекс.Путешествия', 'slug': 'yandex-travel', 'is_active': True, 'handler_class': ''},
            {'name': 'Booking.com', 'slug': 'booking-com', 'is_active': True, 'handler_class': ''},
            {'name': 'Airbnb', 'slug': 'airbnb', 'is_active': True, 'handler_class': ''},
            {'name': 'Островок', 'slug': 'ostrovok', 'is_active': True, 'handler_class': ''},
            {'name': 'Суточно.ру', 'slug': 'sutochno', 'is_active': True, 'handler_class': ''},
            {'name': '101 Отель', 'slug': '101-hotels', 'is_active': True, 'handler_class': ''},
            {'name': 'Тестовый канал', 'slug': 'test-channel', 'is_active': True,
             'handler_class': 'sales_channels.handlers.TestChannelHandler'},
        ]
        created_count = 0
        updated_count = 0
        for data in channels_data:
            channel, created = SalesChannel.objects.update_or_create(slug=data['slug'], defaults=data)
            if created:
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f'  SalesChannel created: {channel.name}'))
            else:
                updated_count += 1
                self.stdout.write(self.style.WARNING(f'  SalesChannel updated: {channel.name}'))
        self.stdout.write(self.style.SUCCESS(f'  {created_count} sales channels created, {updated_count} updated'))

    def seed_superuser(self):
        """Создание суперпользователя"""
        username = 'kujaku'
        email = 'kujaku@yandex.ru'
        password = 'ggmgpy'

        if not User.objects.filter(username=username).exists():
            User.objects.create_superuser(
                username=username,
                email=email,
                password=password
            )
            self.stdout.write(self.style.SUCCESS(f'  Superuser created: {username} (password: {password})'))
        else:
            self.stdout.write(self.style.WARNING(f'  Superuser already exists: {username}'))

    def seed_platform_commissions(self):
        """Создание справочника комиссий платформы"""
        commissions_data = [
            {
                'name': 'Стандартная',
                'commission_percent': 5.0,
                'commission_fixed': 0,
                'description': 'Стандартная комиссия для всех пользователей',
                'is_default': True,
                'charge_service_fee_debt_for_manual_bookings': True,
            },
            {
                'name': 'Партнёрская',
                'commission_percent': 3.0,
                'commission_fixed': 50,
                'description': 'Партнёрская комиссия со скидкой',
                'is_default': False,
            },
            {
                'name': 'Премиальная',
                'commission_percent': 2.0,
                'commission_fixed': 0,
                'description': 'Премиальная комиссия для крупных партнёров',
                'is_default': False,
            },
            {
                'name': 'Бесплатная',
                'commission_percent': 0,
                'commission_fixed': 0,
                'description': 'Комиссия отключена',
                'is_default': False,
            },
        ]

        created_count = 0
        for data in commissions_data:
            commission, created = PlatformCommission.objects.get_or_create(
                name=data['name'],
                defaults={k: v for k, v in data.items() if k != 'name'}
            )
            if created:
                created_count += 1
                self.stdout.write(self.style.SUCCESS(f'  PlatformCommission created: {commission.name}'))
            else:
                self.stdout.write(self.style.WARNING(f'  PlatformCommission already exists: {commission.name}'))

        self.stdout.write(self.style.SUCCESS(f'  {created_count} platform commissions created'))

    def create_user_rate_plans(self, user):
        """
        Ровно 2 тарифа на владельца — «Стандартный» и «Со скидкой 20% от
        3 суток» (производный от «Стандартный»). НЕ по одному тарифу на
        юнит — так выглядело, будто RatePlan жёстко привязан к одной
        единице, хотя на самом деле один тариф подключается сразу ко
        многим юнитам через RatePlanUnit (см. attach_unit/attach_category/
        attach_hotel в rateplans/views.py). Юниты подключаются к этим двум
        общим тарифам в create_hotel_data/create_standalone_unit_data.
        """
        standard_plan = RatePlan.objects.create(
            owner=user, name='Стандартный',
            price_mode='manual', available_front_desk=True, available_booking_engine=True,
            # Гарантия бронирования — предоплата 50% от стоимости первой
            # ночи. Не гейтит оплату через виджет (там всегда только
            # сервисный сбор) — используется как предустановка суммы при
            # ручной фиксации оплаты владельцем (payment_type='deposit').
            guarantee_type='prepayment', guarantee_prepayment_type='percent',
            guarantee_prepayment_percent_base='first_night', guarantee_prepayment_percent=50,
        )
        discount_plan = RatePlan.objects.create(
            owner=user, name='Со скидкой 20% от 3 суток',
            price_mode='derived', derived_from=standard_plan, price_adjustment_percent=20,
            min_nights_mode='manual', min_nights=3,
            available_front_desk=True, available_booking_engine=True,
        )
        self.stdout.write(self.style.SUCCESS(
            f'  RatePlans created for {user.username}: {standard_plan.name}, {discount_plan.name}'
        ))
        return standard_plan, discount_plan

    def create_child_pricing_test_rate_plan(self, user, hotel):
        """
        Отдельный тестовый тариф с обычными И детскими ценами (use_child_pricing=True) —
        не смешивается со стандартными create_user_rate_plans(). Диапазоны на
        август-сентябрь 2026 с недельными "дырками" без цены в каждом месяце —
        специально для проверки на фронте отображения/редактирования
        child_price в шахматке (RatePlan.get_calendar_bulk).
        """
        if user.child_price_age_from is None:
            user.child_price_age_from = 3
            user.child_price_age_to = 12
            user.save(update_fields=['child_price_age_from', 'child_price_age_to'])

        unit = hotel.units.first()
        if not unit:
            return

        rate_plan = RatePlan.objects.create(
            owner=user, name='Тестовый (детские цены)',
            price_mode='manual', pricing_mode='per_guest', use_child_pricing=True,
            available_front_desk=True, available_booking_engine=True,
        )
        rate_plan_unit = RatePlanUnit.objects.create(rate_plan=rate_plan, unit=unit)

        # Пропущены 8-14 августа и 15-21 сентября — недельные "дырки" без
        # цены (в каждом месяце по одной), остальное покрыто ценой.
        priced_ranges = [
            (date(2026, 8, 1), date(2026, 8, 7)),
            (date(2026, 8, 15), date(2026, 8, 21)),
            (date(2026, 8, 22), date(2026, 8, 28)),
            (date(2026, 8, 29), date(2026, 8, 31)),
            (date(2026, 9, 1), date(2026, 9, 7)),
            (date(2026, 9, 8), date(2026, 9, 14)),
            (date(2026, 9, 22), date(2026, 9, 28)),
            (date(2026, 9, 29), date(2026, 9, 30)),
        ]
        for start, end in priced_ranges:
            RatePlanPeriod.objects.create(
                rate_plan_unit=rate_plan_unit, start_date=start, end_date=end,
                price=1000, child_price=400, is_active=True,
            )

        self.stdout.write(self.style.SUCCESS(
            f'  RatePlan created for {user.username}: {rate_plan.name} on {unit.name} '
            f'(недельные дырки без цены в августе и сентябре)'
        ))

    def create_hotel_data(self, user, hotel_name, city, units_data, services_data, guests_data, booking_data,
                           standard_plan, discount_plan, pay_in_full=True):
        """
        Вспомогательный метод для создания отеля с данными
        """
        # Создаём отель
        hotel = Hotel.objects.create(
            user=user,
            name=hotel_name,
            description=f'Отличный отель в {city} для тестирования API',
            address=f'ул. {city}, д. 1',
            city=city,
            country='Россия',
            phone='+7 999 111-22-33',
            email=f'hotel_{city.lower()}@test.com',
            website=f'https://{city.lower()}-hotel.com',
            is_active=True
        )
        self.stdout.write(self.style.SUCCESS(f'  Hotel created: {hotel.name}'))

        # Категория для демонстрации общих фото/видео на несколько
        # одинаковых номеров (use_shared_media) — сюда попадёт первый номер
        # из units_data, остальные остаются вне категории.
        category = UnitCategory.objects.create(
            hotel=hotel,
            name='Стандартные номера',
            description='Номера с одинаковой отделкой и фотографиями',
            use_shared_media=True,
        )
        self.stdout.write(self.style.SUCCESS(f'  UnitCategory created: {category.name}'))

        # Создаём единицы (номера)
        units = []
        for i, unit_data in enumerate(units_data):
            unit = Unit.objects.create(
                hotel=hotel,
                category=category if i == 0 else None,
                name=unit_data['name'],
                description=unit_data['description'],
                adult_capacity=unit_data['adult_capacity'],
                is_active=unit_data.get('is_available', True)
            )
            units.append(unit)
            self.stdout.write(self.style.SUCCESS(f'  Unit created: {unit.name}'))

            # Подключаем юнит к двум общим тарифам владельца (создаются один
            # раз в create_user_rate_plans, а не по одному на юнит). Цена
            # задаётся через RatePlanPeriod на конкретном (rate_plan, unit) —
            # у каждого юнита своя цена, даже если тариф общий. Юниты без
            # 'prices' в unit_data подключаются без цены — демонстрирует
            # предупреждение о непроставленных ценах в dashboard.stats.
            rate_plan_unit = RatePlanUnit.objects.create(rate_plan=standard_plan, unit=unit)
            RatePlanUnit.objects.create(rate_plan=discount_plan, unit=unit)
            if 'prices' in unit_data:
                for price_data in unit_data['prices']:
                    RatePlanPeriod.objects.create(
                        rate_plan_unit=rate_plan_unit,
                        start_date=price_data['start_date'],
                        end_date=price_data['end_date'],
                        price=price_data['price'],
                        is_active=True
                    )
                self.stdout.write(self.style.SUCCESS(f'  {unit.name} attached to {standard_plan.name}/{discount_plan.name} with prices'))
            else:
                self.stdout.write(self.style.SUCCESS(f'  {unit.name} attached to {standard_plan.name}/{discount_plan.name} without prices'))

        # Создаём услуги (без привязки к отелю, будут привязаны к единицам через UnitService)
        services = []
        for service_data in services_data:
            service = Service.objects.create(
                user=user,
                name=service_data['name'],
                description=service_data['description'],
                price=service_data['price'],
                is_active=True
            )
            services.append(service)
            self.stdout.write(self.style.SUCCESS(f'  Service created: {service.name}'))

        # Привязываем услуги к единицам через UnitService
        for unit in units:
            for service in services:
                UnitService.objects.create(
                    unit=unit,
                    service=service,
                    is_available=True
                )
        self.stdout.write(self.style.SUCCESS('  Unit services linked successfully!'))

        # Создаём гостей
        guests = []
        for guest_data in guests_data:
            guest = Guest.objects.create(
                created_by=user,
                first_name=guest_data['first_name'],
                last_name=guest_data['last_name'],
                email=guest_data['email'],
                phone=guest_data['phone'],
                document_type=guest_data.get('document_type'),
                document_number=guest_data.get('document_number'),
                comment=guest_data.get('comment', '')
            )
            guests.append(guest)
            self.stdout.write(self.style.SUCCESS(f'  Guest created: {guest}'))

        # Создаём бронирование
        booking = Booking.objects.create(
            unit=units[booking_data['unit_index']],
            rate_plan=standard_plan,
            check_in=booking_data['check_in'],
            check_out=booking_data['check_out'],
            guests_count=booking_data['guests_count'],
            status=booking_data.get('status', 'confirmed'),
            comment=booking_data.get('comment', 'Тестовое бронирование')
        )

        # Добавляем гостей к бронированию
        for i, guest in enumerate(guests):
            BookingGuest.objects.create(
                booking=booking,
                guest=guest,
                is_main=(i == 0)
            )

        # Добавляем услуги к бронированию
        for service in services:
            BookingService.objects.create(
                booking=booking,
                service=service,
                quantity=1,
                price_at_booking=service.price
            )

        # Пересчитываем цену
        booking.save()
        self.stdout.write(self.style.SUCCESS(
            f'  Booking created: {booking} (total: {booking.total_price} ₽)'
        ))

        # Оплата напрямую владельцу (мимо сервиса) на полную сумму — без этого
        # бронь числилась бы confirmed, но полностью неоплаченной (amount_due
        # = total_price), что не бьётся со статусом на витрине. pay_in_full=False
        # только для брони, которую дальше донастраивает seed_test_payments()
        # (сервисный сбор + свой manual) — иначе получилось бы задвоение.
        if pay_in_full:
            from payments.services import record_manual_booking_payment
            record_manual_booking_payment(booking, payment_type='full')

        return hotel

    def create_standalone_unit_data(self, user, unit_name, city, base_price, adult_capacity, services_data, guests_data,
                                     booking_data, standard_plan, discount_plan, pay_in_full=True):
        """
        Вспомогательный метод для создания самостоятельной единицы (без отеля) с данными
        """
        # Создаём единицу без отеля — с собственными полями вместо наследуемых от отеля
        unit = Unit.objects.create(
            owner=user,
            hotel=None,
            name=unit_name,
            description=f'Уютные апартаменты в {city}',
            address=f'ул. {city}, д. 5',
            city=city,
            country='Россия',
            adult_capacity=adult_capacity,
            # timezone/language/check_in_time/check_out_time не заданы —
            # наследуются от владельца (accounts.User, дефолты как раз
            # Europe/Moscow/ru/14:00/12:00); currency теперь только на User.
            is_active=True
        )
        self.stdout.write(self.style.SUCCESS(f'  Standalone unit created: {unit.name}'))

        # Подключаем единицу к тем же двум общим тарифам владельца, что и
        # юниты отелей (создаются один раз в create_user_rate_plans) —
        # сезонная цена задаётся через RatePlanPeriod на этой конкретной
        # (rate_plan, unit)-связке, тариф остаётся общим.
        rate_plan_unit = RatePlanUnit.objects.create(rate_plan=standard_plan, unit=unit)
        RatePlanUnit.objects.create(rate_plan=discount_plan, unit=unit)
        RatePlanPeriod.objects.create(
            rate_plan_unit=rate_plan_unit,
            start_date=date(2026, 6, 1),
            end_date=date(2026, 8, 31),
            price=base_price * 1.5,
            is_active=True
        )
        self.stdout.write(self.style.SUCCESS(
            f'  {unit.name} attached to {standard_plan.name}/{discount_plan.name} (летний сезон)'
        ))

        # Создаём услуги (без привязки, будут привязаны к единице через UnitService)
        services = []
        for service_data in services_data:
            service = Service.objects.create(
                user=user,
                name=service_data['name'],
                description=service_data['description'],
                price=service_data['price'],
                is_active=True
            )
            services.append(service)
            self.stdout.write(self.style.SUCCESS(f'  Service created: {service.name}'))

        # Привязываем услуги к единице через UnitService
        for service in services:
            UnitService.objects.create(
                unit=unit,
                service=service,
                is_available=True
            )
        self.stdout.write(self.style.SUCCESS('  Unit services linked successfully!'))

        # Создаём гостей
        guests = []
        for guest_data in guests_data:
            guest = Guest.objects.create(
                created_by=user,
                first_name=guest_data['first_name'],
                last_name=guest_data['last_name'],
                email=guest_data['email'],
                phone=guest_data['phone'],
                document_type=guest_data.get('document_type'),
                document_number=guest_data.get('document_number'),
                comment=guest_data.get('comment', '')
            )
            guests.append(guest)
            self.stdout.write(self.style.SUCCESS(f'  Guest created: {guest}'))

        # Создаём бронирование
        booking = Booking.objects.create(
            unit=unit,
            rate_plan=standard_plan,
            check_in=booking_data['check_in'],
            check_out=booking_data['check_out'],
            guests_count=booking_data['guests_count'],
            status=booking_data.get('status', 'confirmed'),
            comment=booking_data.get('comment', 'Тестовое бронирование апартаментов')
        )

        # Добавляем гостей к бронированию
        for i, guest in enumerate(guests):
            BookingGuest.objects.create(
                booking=booking,
                guest=guest,
                is_main=(i == 0)
            )

        # Добавляем услуги к бронированию
        for service in services:
            BookingService.objects.create(
                booking=booking,
                service=service,
                quantity=1,
                price_at_booking=service.price
            )

        booking.save()
        self.stdout.write(self.style.SUCCESS(
            f'  Booking for standalone unit created: {booking} (total: {booking.total_price} ₽)'
        ))

        # См. комментарий в create_hotel_data — без оплаты бронь была бы
        # confirmed, но полностью неоплаченной. pay_in_full=False только для
        # брони, которую дальше донастраивает seed_test_payments() — она же
        # Booking.objects.first() на тот момент (Meta.ordering=-created_at,
        # т.е. последняя из уже созданных на момент вызова).
        if pay_in_full:
            from payments.services import record_manual_booking_payment
            record_manual_booking_payment(booking, payment_type='full')

        return unit

    def seed_test_payments(self):
        """Создание тестовых платежей"""
        user = User.objects.filter(username='test').first()
        if not user:
            self.stdout.write(self.style.WARNING('  Test user not found, skipping payments'))
            return

        # Берём первого гостя и бронирование ВЛАДЕЛЬЦА user (не Booking.objects.first() —
        # Booking.Meta.ordering = -created_at, так что это была бы ПОСЛЕДНЯЯ созданная
        # бронь вообще, которая на момент вызова этого метода могла принадлежать
        # ДРУГОМУ пользователю — тогда платёж записывался бы под user, а бронь под
        # чужим отелем, задваивая/путая чужую выручку).
        guest = Guest.objects.first()
        booking = Booking.objects.filter(unit__hotel__user=user).order_by('id').first()
        if not guest or not booking:
            self.stdout.write(self.style.WARNING('  Guest or booking not found, skipping payments'))
            return

        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            self.stdout.write(self.style.WARNING('  Payment provider not found, skipping payments'))
            return

        # 1. Сервисный сбор платформы за бронирование (оплачен) — единственный
        # вид платежа, реально проходящий через наш эквайринг. total_price
        # брони не трогаем — сбор входит в неё как часть, а не вычитается
        # (см. Booking.get_paid_amount).
        payment = Payment.objects.create(
            user=user,
            booking=booking,
            provider=provider,
            amount=750,
            payment_type='service_fee',
            status='paid',
            customer_email='customer@example.com',
            customer_name='Тестовый Клиент',
            customer_phone='+7 999 111-22-33',
            external_id='test_payment_123',
            paid_at=timezone.now()
        )
        payment.calculate_commission()
        payment.save()
        self.stdout.write(self.style.SUCCESS(f'  Test service fee payment created: {payment}'))

        # 2. Тестовый платёж на пополнение баланса (оплачен)
        balance_payment = Payment.objects.create(
            user=user,
            booking=None,
            provider=provider,
            amount=1000,
            payment_type='balance',
            status='paid',
            customer_email=user.email,
            customer_name=user.username,
            customer_phone='+7 999 123-45-67',
            external_id='test_balance_456',
            paid_at=timezone.now()
        )
        balance_payment.calculate_commission()
        balance_payment.save()
        self.stdout.write(self.style.SUCCESS(f'  Balance payment created: {balance_payment}'))

        # 3. Сервисный сбор в статусе 'pending' (гость ещё не завершил оплату)
        pending_payment = Payment.objects.create(
            user=user,
            booking=booking,
            provider=provider,
            amount=300,
            payment_type='service_fee',
            status='pending',
            customer_email='pending@example.com',
            customer_name='Ожидающий Клиент',
            customer_phone='+7 999 222-33-44',
            external_id='test_pending_789',
        )
        pending_payment.calculate_commission()
        pending_payment.save()
        self.stdout.write(self.style.SUCCESS(f'  Pending service fee payment created: {pending_payment}'))

        # 4. Оплата проживания напрямую владельцу (мимо платформы) — типичный
        # случай для любой брони, не только ручной. Сервисный сбор (750,
        # см. п.1) тоже засчитывается в total_price (см. Booking.get_amount_due) —
        # поэтому manual берём остатком, а не всей total_price поверх сбора,
        # иначе бронь оказалась бы переплачена.
        manual_payment = Payment.objects.create(
            user=user,
            booking=booking,
            amount=booking.total_price - 750,
            payment_type='manual',
            status='paid',
            customer_email='customer@example.com',
            customer_name='Тестовый Клиент',
            customer_phone='+7 999 111-22-33',
            paid_at=timezone.now()
        )
        manual_payment.calculate_commission()
        manual_payment.save()
        self.stdout.write(self.style.SUCCESS(f'  Manual (direct) payment created: {manual_payment}'))

    def seed_monthly_service_fee_bookings(self):
        """
        Демо-брони (is_manual=True — total_price задаётся напрямую, без
        привязки к тарифу/шахматке цен, чтобы не зависеть от покрытия ценой
        в конкретном месяце) на каждый месяц от текущего до конца года — по
        6 штук: тройка «виджетная» (source=widget, с оплаченным сервисным
        сбором) и тройка «ручная» (source=owner, вообще без сервисного
        сбора — как будто гость рассчитался с владельцем напрямую, мимо
        сервиса). Внутри каждой тройки — три стадии одной и той же истории:
        - pending — ожидает подтверждения владельцем, ничего не оплачено;
        - confirmed — подтверждена, но доход владельца ещё не получен
          (у виджетной тройки сбор уже оплачен — это и есть то, что вывело
          её из pending, — а вот доля владельца ещё нет);
        - confirmed + полностью оплачена — доход владельца получен
          полностью (доп. остаток через record_additional_manual_payment
          для виджетной, вся сумма через record_manual_booking_payment для
          ручной).
        Сервисный сбор (750) засчитывается в total_price (см.
        Booking.get_amount_due) — доход владельца добираем ОСТАТКОМ
        (rack_rate - fee_amount), а не отдельной total_price поверх сбора,
        иначе бронь была бы переплачена.

        На ТЕКУЩИЙ месяц полностью оплаченная бронь в каждой тройке
        донастраивается дальше — через настоящие сервисные функции (а не
        напрямую Payment.objects.create(status='refunded'), чтобы
        refunded_amount/refunded_at были согласованы с dashboard.revenue,
        см. payments.models.Payment.process_refund):
        - виджетная — отменена, сервисный сбор возвращён (bookings.services.
          cancel_booking + Payment.process_refund — авто-возврат в
          cancel_booking здесь не сработает, чек-ин уже в прошлом
          относительно даты сидирования, поэтому возврат довершаем явно),
          часть дохода владельца возвращена гостю (record_manual_refund);
        - ручная — уже завершена (заезд/выезд фактически произошли).
        """
        from payments.services import record_additional_manual_payment, record_manual_booking_payment
        from bookings.services import cancel_booking, record_manual_refund

        user = User.objects.filter(username='test').first()
        if not user:
            self.stdout.write(self.style.WARNING('  Test user not found, skipping monthly service fee bookings'))
            return

        # order_by('id') — без него .first() без явного порядка не гарантирует
        # один и тот же отель/юнит между запусками (обнаружено при проверке
        # идемпотентности guard'а ниже: повторный вызов молча попал в другой
        # юнит вместо пропуска, создав НОВЫЙ полный набор в чужом юните).
        hotel = Hotel.objects.filter(user=user).order_by('id').first()
        unit = hotel.units.order_by('id').first() if hotel else None
        if not unit:
            self.stdout.write(self.style.WARNING('  No unit found, skipping monthly service fee bookings'))
            return

        # Идемпотентность: в отличие от остальных seed_* методов (get_or_create
        # везде), этот блок создаёт брони через голый Booking.objects.create()
        # без проверки на уже существующие. Повторный запуск seed_all на той
        # же БД раньше молча создавал ВТОРОЙ полный набор броней на ТЕ ЖЕ даты
        # в том же юните (day = 2 + ... — детерминированная формула, каждый
        # прогон бьёт в одни и те же даты) — реальное двойное бронирование,
        # из-за которого is_available_for_dates потом совершенно правильно
        # отказывался редактировать любую из пары (баг обнаружен и данные
        # почищены вручную 2026-08-13, см. память проекта).
        if Booking.objects.filter(unit=unit, comment__startswith='Демо-бронь для помесячной статистики').exists():
            self.stdout.write(self.style.WARNING(
                '  Monthly demo bookings already exist for this unit, skipping '
                '(re-running would double-book the same dates)'
            ))
            return

        provider = PaymentProvider.objects.filter(is_active=True, is_default=True).first()
        if not provider:
            self.stdout.write(
                self.style.WARNING('  Payment provider not found, skipping monthly service fee bookings'))
            return

        guest, _ = Guest.objects.get_or_create(
            email='monthly_seed@example.com',
            defaults=dict(
                created_by=user, first_name='Помесячный', last_name='Гость',
                phone='+7 999 555-00-00',
            )
        )

        rack_rate = Decimal('15000')
        fee_amount = Decimal('750')
        stages = ['pending', 'confirmed_unpaid', 'confirmed_paid']

        year = timezone.now().year
        current_month = timezone.now().month
        created_count = 0
        for month in range(current_month, 13):
            for has_fee in (True, False):
                group_label = 'с сервисным сбором' if has_fee else 'без сервисного сбора (ручная)'
                for stage_index, stage in enumerate(stages):
                    day = 2 + (0 if has_fee else 12) + stage_index * 4
                    check_in = date(year, month, day)
                    check_out = check_in + timedelta(days=3)
                    status = 'pending' if stage == 'pending' else 'confirmed'
                    booking = Booking.objects.create(
                        unit=unit, check_in=check_in, check_out=check_out, guests_count=2,
                        is_manual=True, total_price=rack_rate, status=status,
                        source='widget' if has_fee else 'owner',
                        comment=f'Демо-бронь для помесячной статистики (seed_all) — {group_label}, {stage}',
                    )
                    BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)

                    if stage != 'pending':
                        paid_at = timezone.make_aware(datetime(year, month, day, 12, 0))

                        if has_fee:
                            fee_payment = Payment.objects.create(
                                user=user, booking=booking, provider=provider, amount=fee_amount,
                                payment_type='service_fee', status='paid',
                                customer_email=guest.email, customer_name=guest.get_full_name(),
                                customer_phone=guest.phone, paid_at=paid_at,
                            )
                            fee_payment.calculate_commission()
                            fee_payment.save()

                        if stage == 'confirmed_paid':
                            if has_fee:
                                manual_payment = record_additional_manual_payment(
                                    booking, amount=rack_rate - fee_amount
                                )
                            else:
                                manual_payment = record_manual_booking_payment(booking, payment_type='full')
                            # paid_at по умолчанию = timezone.now() (реальное "сейчас" сидирования) —
                            # переносим на дату брони, иначе весь доход владельца окажется в одном
                            # месяце (когда реально запускался seed), а не размазан по месяцам брони.
                            Payment.objects.filter(pk=manual_payment.pk).update(paid_at=paid_at)

                            if month == current_month:
                                if has_fee:
                                    cancel_booking(booking, reason='owner', comment='Гость передумал')
                                    for service_fee_payment in booking.payments.filter(
                                        payment_type='service_fee', status='paid'
                                    ):
                                        service_fee_payment.process_refund()
                                    record_manual_refund(booking, amount=Decimal('5000'))
                                else:
                                    booking.actual_check_in_at = timezone.make_aware(
                                        datetime(year, month, day, 14, 0)
                                    )
                                    booking.actual_check_out_at = timezone.make_aware(
                                        datetime(year, month, check_out.day, 12, 0)
                                    )
                                    booking.status = 'completed'
                                    booking.save()

                    created_count += 1

        self.stdout.write(self.style.SUCCESS(
            f'  {created_count} monthly demo bookings created ({current_month}-12/{year})'
        ))

    def seed_debt_demo_data(self):
        """
        Демо-история долга (оба реестра) для test_user_1 — чтобы можно было
        руками проверить весь набор состояний UI погашения долга: месяц,
        погашенный суперпользователем как "оплачено" (superuser_paid), месяц,
        списанный без оплаты (superuser_writeoff), свежий непогашенный месяц,
        отменённая бронь со сторнированным долгом, и демо тарифного долга.
        """
        from payments.models import TariffDebt, ServiceFeeDebt
        from payments.services import apply_debt_settlement

        user = User.objects.filter(username='test').first()
        if not user:
            self.stdout.write(self.style.WARNING('  Test user not found, skipping debt demo data'))
            return
        if ServiceFeeDebt.objects.filter(owner=user).exists() or TariffDebt.objects.filter(owner=user).exists():
            self.stdout.write(self.style.WARNING('  Debt demo data already exists for test user, skipping'))
            return

        hotel = Hotel.objects.filter(user=user).order_by('id').first()
        unit = hotel.units.order_by('id').first() if hotel else None
        if not unit:
            self.stdout.write(self.style.WARNING('  No unit found, skipping debt demo data'))
            return

        guest, _ = Guest.objects.get_or_create(
            email='debt_seed@example.com',
            defaults=dict(created_by=user, first_name='Должник', last_name='Демо', phone='+7 999 555-11-11'),
        )

        superuser = User.objects.filter(is_superuser=True).order_by('id').first()
        now = timezone.now()

        def month_start(offset):
            y, m = now.year, now.month - offset
            while m <= 0:
                m += 12
                y -= 1
            return date(y, m, 1)

        fee_amount = Decimal('750')

        def make_manual_booking(check_in, comment):
            booking = Booking.objects.create(
                unit=unit, check_in=check_in, check_out=check_in + timedelta(days=2), guests_count=1,
                is_manual=True, total_price=Decimal('15000'), status='completed', source='owner',
                comment=comment,
            )
            BookingGuest.objects.create(booking=booking, guest=guest, is_main=True)
            return booking

        # Два месяца назад — погашен суперпользователем как "оплачено"
        m2 = month_start(2)
        booking_paid = make_manual_booking(
            date(m2.year, m2.month, 5),
            'Демо-бронь для истории долга (seed_all) — месяц погашен (superuser_paid)',
        )
        debt_paid = ServiceFeeDebt.objects.create(owner=user, booking=booking_paid, amount=fee_amount, month=m2)
        apply_debt_settlement(
            user, service_fee_debt_ids=[debt_paid.id], settled_via='superuser_paid', settled_by=superuser,
        )

        # Месяц назад — списан суперпользователем без оплаты
        m1 = month_start(1)
        booking_writeoff = make_manual_booking(
            date(m1.year, m1.month, 5),
            'Демо-бронь для истории долга (seed_all) — месяц списан (superuser_writeoff)',
        )
        debt_writeoff = ServiceFeeDebt.objects.create(
            owner=user, booking=booking_writeoff, amount=fee_amount, month=m1
        )
        apply_debt_settlement(
            user, service_fee_debt_ids=[debt_writeoff.id], settled_via='superuser_writeoff', settled_by=superuser,
        )

        # Текущий месяц — свежий непогашенный долг
        m0 = month_start(0)
        booking_open = make_manual_booking(
            date.today(),
            'Демо-бронь для истории долга (seed_all) — текущий месяц, непогашено',
        )
        ServiceFeeDebt.objects.create(owner=user, booking=booking_open, amount=fee_amount, month=m0)

        # Отменённая бронь со сторнированным долгом
        booking_canceled = make_manual_booking(
            date.today(),
            'Демо-бронь для истории долга (seed_all) — отменена, долг сторнирован',
        )
        debt_canceled = ServiceFeeDebt.objects.create(
            owner=user, booking=booking_canceled, amount=fee_amount, month=m0
        )
        debt_canceled.is_reversed = True
        debt_canceled.reversed_at = timezone.now()
        debt_canceled.save(update_fields=['is_reversed', 'reversed_at'])
        booking_canceled.status = 'canceled'
        booking_canceled.cancellation_reason = 'owner'
        booking_canceled.save(update_fields=['status', 'cancellation_reason'])

        # Демо тарифного долга — как если бы автопродление списало часть с
        # баланса, а остаток ушёл в долг (упрощённо, без реального Payment).
        if user.tariff_id:
            TariffDebt.objects.create(owner=user, tariff=user.tariff, amount=Decimal('200'), month=m0)

        self.stdout.write(self.style.SUCCESS('  Debt demo data created for test user'))

    def seed_test_user_1(self):
        """Создание первого тестового пользователя с отелем и апартаментами"""
        username = 'test'
        email = 'test@example.com'
        password = 'test'

        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'password': 'test'
            }
        )

        if created:
            user.set_password(password)
            tariff = Tariff.objects.get(plan__is_trial=True)
            user.tariff = tariff
            user.subscription_expires_at = timezone.now() + timedelta(days=tariff.duration_days)
            user.company_name = 'Тестовая компания'
            user.phone = '+7 999 123-45-67'
            user.save()

            # Назначаем комиссию пользователю
            default_commission = PlatformCommission.objects.filter(is_default=True).first()
            if default_commission:
                user.platform_commission = default_commission
                user.save()
                self.stdout.write(
                    self.style.SUCCESS(f'  PlatformCommission assigned to {username}: {default_commission.name}'))

            Transaction.objects.create(
                user=user,
                amount=1000,
                transaction_type='deposit',
                description='Начальный баланс для тестирования'
            )

            self.stdout.write(self.style.SUCCESS(f'  Test user created: {username} (password: {password})'))

            standard_plan, discount_plan = self.create_user_rate_plans(user)

            # Создаём отель
            hotel_data = {
                'hotel_name': 'Гранд Отель',
                'city': 'Москва',
                'units_data': [
                    {
                        'name': 'Президентский люкс',
                        'description': 'Роскошный номер с панорамным видом на Кремль',
                        'adult_capacity': 4,
                        'prices': [
                            {'start_date': date(2026, 6, 1), 'end_date': date(2026, 8, 31), 'price': 35000},
                            {'start_date': date(2026, 12, 20), 'end_date': date(2026, 1, 10), 'price': 45000},
                        ]
                    },
                    {
                        'name': 'Делюкс',
                        'description': 'Просторный номер с видом на город',
                        'adult_capacity': 2,
                        'prices': [
                            {'start_date': date(2026, 6, 1), 'end_date': date(2026, 8, 31), 'price': 20000},
                        ]
                    },
                    {
                        'name': 'Стандарт',
                        'description': 'Уютный номер для комфортного отдыха',
                        'adult_capacity': 2,
                    },
                ],
                'services_data': [
                    {
                        'name': 'Завтрак шведский стол',
                        'description': 'Шведский стол с 7:00 до 10:00',
                        'price': 800,
                    },
                    {
                        'name': 'Фитнес-центр',
                        'description': 'Тренажерный зал и бассейн',
                        'price': 1500,
                    },
                    {
                        'name': 'Конференц-зал',
                        'description': 'Зал для переговоров на 20 человек',
                        'price': 5000,
                    },
                ],
                'guests_data': [
                    {
                        'first_name': 'Алексей',
                        'last_name': 'Смирнов',
                        'email': 'alexey@example.com',
                        'phone': '+7 999 111-22-33',
                        'document_type': 'passport_rf', 'document_number': '1234 567890',
                        'comment': 'VIP-клиент'
                    },
                    {
                        'first_name': 'Елена',
                        'last_name': 'Смирнова',
                        'email': 'elena@example.com',
                        'phone': '+7 999 111-44-55',
                        'document_type': 'passport_rf', 'document_number': '1234 567891',
                    },
                ],
                'booking_data': {
                    'unit_index': 0,
                    'check_in': date(2026, 7, 15),
                    'check_out': date(2026, 7, 18),
                    'guests_count': 2,
                    'status': 'confirmed',
                    'comment': 'Бронирование для бизнес-встречи'
                }
            }

            hotel = self.create_hotel_data(
                user, **hotel_data, standard_plan=standard_plan, discount_plan=discount_plan, pay_in_full=False
            )
            self.create_child_pricing_test_rate_plan(user, hotel)

            # Создаём апартаменты
            standalone_unit_data = {
                'unit_name': 'Апартаменты на Тверской',
                'city': 'Москва',
                'base_price': 10000,
                'adult_capacity': 4,
                'services_data': [
                    {
                        'name': 'Уборка',
                        'description': 'Ежедневная уборка апартаментов',
                        'price': 1500,
                    },
                    {
                        'name': 'Wi-Fi',
                        'description': 'Высокоскоростной интернет',
                        'price': 0,
                    },
                    {
                        'name': 'Трансфер из аэропорта',
                        'description': 'Встреча в аэропорту',
                        'price': 2500,
                    },
                ],
                'guests_data': [
                    {
                        'first_name': 'Сергей',
                        'last_name': 'Иванов',
                        'email': 'sergey@example.com',
                        'phone': '+7 999 222-33-44',
                        'document_type': 'passport_rf', 'document_number': '4321 567890',
                        'comment': 'Постоянный клиент'
                    },
                    {
                        'first_name': 'Ольга',
                        'last_name': 'Иванова',
                        'email': 'olga@example.com',
                        'phone': '+7 999 222-55-66',
                        'document_type': 'passport_rf', 'document_number': '4321 567891',
                    },
                ],
                'booking_data': {
                    'check_in': date(2026, 8, 1),
                    'check_out': date(2026, 8, 4),
                    'guests_count': 2,
                    'status': 'confirmed',
                    'comment': 'Отдых в центре Москвы'
                }
            }

            self.create_standalone_unit_data(user, **standalone_unit_data, standard_plan=standard_plan, discount_plan=discount_plan)

        else:
            self.stdout.write(self.style.WARNING(f'  Test user already exists: {username}'))

    def seed_test_user_2(self):
        """Создание второго тестового пользователя с отелем и апартаментами"""
        username = 'test2'
        email = 'test2@example.com'
        password = 'test2'

        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                'email': email,
                'password': 'test2'
            }
        )

        if created:
            user.set_password(password)
            tariff = Tariff.objects.get(plan__is_trial=True)
            user.tariff = tariff
            user.subscription_expires_at = timezone.now() + timedelta(days=tariff.duration_days)
            user.company_name = 'Тестовая компания 2'
            user.phone = '+7 999 987-65-43'
            user.save()

            Transaction.objects.create(
                user=user,
                amount=2000,
                transaction_type='deposit',
                description='Начальный баланс для тестирования'
            )

            self.stdout.write(self.style.SUCCESS(f'  Test user created: {username} (password: {password})'))

            standard_plan, discount_plan = self.create_user_rate_plans(user)

            # Создаём отель
            hotel_data = {
                'hotel_name': 'Солнечный берег',
                'city': 'Сочи',
                'units_data': [
                    {
                        'name': 'Сьют с видом на море',
                        'description': 'Роскошный номер с видом на Чёрное море',
                        'adult_capacity': 3,
                        'prices': [
                            {'start_date': date(2026, 6, 1), 'end_date': date(2026, 9, 30), 'price': 45000},
                            {'start_date': date(2026, 12, 25), 'end_date': date(2026, 1, 15), 'price': 55000},
                        ]
                    },
                    {
                        'name': 'Семейный',
                        'description': 'Просторный номер для семьи с детьми',
                        'adult_capacity': 4,
                        'prices': [
                            {'start_date': date(2026, 7, 1), 'end_date': date(2026, 8, 31), 'price': 25000},
                        ]
                    },
                    {
                        'name': 'Эконом',
                        'description': 'Бюджетный номер для командировок',
                        'adult_capacity': 1,
                    },
                ],
                'services_data': [
                    {
                        'name': 'Завтрак континентальный',
                        'description': 'Легкий завтрак с 8:00 до 11:00',
                        'price': 600,
                    },
                    {
                        'name': 'Спа-центр',
                        'description': 'Сауна, массаж, хамам',
                        'price': 3500,
                    },
                    {
                        'name': 'Трансфер',
                        'description': 'Встреча в аэропорту',
                        'price': 2000,
                    },
                ],
                'guests_data': [
                    {
                        'first_name': 'Михаил',
                        'last_name': 'Козлов',
                        'email': 'mikhail@example.com',
                        'phone': '+7 999 222-33-44',
                        'document_type': 'passport_rf', 'document_number': '5678 901234',
                        'comment': 'Постоянный клиент'
                    },
                    {
                        'first_name': 'Анна',
                        'last_name': 'Козлова',
                        'email': 'anna@example.com',
                        'phone': '+7 999 222-55-66',
                        'document_type': 'passport_rf', 'document_number': '5678 901235',
                    },
                    {
                        'first_name': 'Дмитрий',
                        'last_name': 'Козлов',
                        'email': 'dmitry@example.com',
                        'phone': '+7 999 222-77-88',
                        'document_type': 'passport_rf', 'document_number': '5678 901236',
                    },
                ],
                'booking_data': {
                    'unit_index': 0,
                    'check_in': date(2026, 8, 1),
                    'check_out': date(2026, 8, 5),
                    'guests_count': 3,
                    'status': 'confirmed',
                    'comment': 'Семейный отдых'
                }
            }

            hotel = self.create_hotel_data(user, **hotel_data, standard_plan=standard_plan, discount_plan=discount_plan)
            self.create_child_pricing_test_rate_plan(user, hotel)

            # Создаём апартаменты
            standalone_unit_data = {
                'unit_name': 'Апартаменты у моря',
                'city': 'Сочи',
                'base_price': 8000,
                'adult_capacity': 3,
                'services_data': [
                    {
                        'name': 'Уборка',
                        'description': 'Ежедневная уборка апартаментов',
                        'price': 1000,
                    },
                    {
                        'name': 'Wi-Fi',
                        'description': 'Высокоскоростной интернет',
                        'price': 0,
                    },
                    {
                        'name': 'Парковка',
                        'description': 'Охраняемая парковка',
                        'price': 500,
                    },
                ],
                'guests_data': [
                    {
                        'first_name': 'Игорь',
                        'last_name': 'Морозов',
                        'email': 'igor@example.com',
                        'phone': '+7 999 333-44-55',
                        'document_type': 'passport_rf', 'document_number': '8765 432109',
                        'comment': 'Предпочитает апартаменты'
                    },
                ],
                'booking_data': {
                    'check_in': date(2026, 7, 20),
                    'check_out': date(2026, 7, 23),
                    'guests_count': 2,
                    'status': 'confirmed',
                    'comment': 'Отдых у моря'
                }
            }

            self.create_standalone_unit_data(user, **standalone_unit_data, standard_plan=standard_plan, discount_plan=discount_plan)

        else:
            self.stdout.write(self.style.WARNING(f'  Test user already exists: {username}'))