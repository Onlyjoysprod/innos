from django.core.management.base import BaseCommand

from bookings.services import expire_unpaid_bookings


class Command(BaseCommand):
    """
    Отменяет awaiting_payment брони, у которых истёк таймаут оплаты
    (PaymentProvider.payment_link_ttl_minutes) — гость получил ссылку на
    оплату (или должен был бы), но не оплатил вовремя. См.
    bookings.services.expire_unpaid_bookings для полной логики.

    В отличие от complete_past_bookings (раз в сутки), рассчитана на частый
    запуск через cron — таймауты провайдеров измеряются в минутах, а не
    днях, и даты нужно освобождать быстро:

        */5 * * * * /path/to/venv/bin/python manage.py expire_unpaid_bookings
    """
    help = 'Отменяет неоплаченные брони с истёкшим таймаутом провайдера'

    def handle(self, *args, **options):
        expired = expire_unpaid_bookings()
        self.stdout.write(self.style.SUCCESS(f'Отменено неоплаченных броней: {len(expired)}'))
