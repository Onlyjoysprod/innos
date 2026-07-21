# payments/views.py

from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from core.permissions import IsAccountOwner, get_effective_owner
from .models import Payment, PaymentProvider
from .serializers import PaymentSerializer, PaymentCreateSerializer, PaymentProviderSerializer
from .filters_api import PaymentFilter


class PaymentViewSet(viewsets.ModelViewSet):
    # Менеджер видит платежи (для операционки — знать, оплачена ли бронь),
    # но создавать/повторять/отменять/возвращать платежи не может —
    # IsAccountOwner пропускает только чтение для не-владельца.
    permission_classes = [permissions.IsAuthenticated, IsAccountOwner]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = PaymentFilter
    ordering_fields = ['created_at', 'paid_at', 'amount', 'status']

    def get_serializer_class(self):
        if self.action == 'create':
            return PaymentCreateSerializer
        return PaymentSerializer

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Payment.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Payment.objects.filter(user=owner) if owner else Payment.objects.none()
        return Payment.objects.filter(user=user.effective_owner)
    
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = serializer.save()
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def export(self, request):
        """CSV-выгрузка платежей с учётом текущих фильтров/прав (те же query-параметры, что и у списка)."""
        import csv
        from django.http import HttpResponse

        queryset = self.filter_queryset(self.get_queryset()).select_related('user', 'provider')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="payments.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Пользователь', 'Тип', 'Статус', 'Сумма', 'Комиссия',
            'Провайдер', 'Создан', 'Оплачен',
        ])
        for payment in queryset:
            writer.writerow([
                payment.id, str(payment.user), payment.get_payment_type_display(),
                payment.get_status_display(), payment.amount, payment.commission,
                payment.provider.name if payment.provider else '', payment.created_at, payment.paid_at,
            ])
        return response

    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        """Повторно создать платёж у провайдера (если статус created или failed)."""
        payment = self.get_object()
        if payment.status not in ['created', 'failed']:
            raise ValidationError(_("Платёж нельзя повторить в текущем статусе"))

        from .handlers import get_handler
        handler = get_handler(payment.provider)
        result = handler.create_payment(payment)

        payment.external_id = result['external_id']
        payment.payment_url = result['payment_url']
        payment.external_status = result['external_status']
        payment.status = 'pending'
        payment.save()

        return Response(PaymentSerializer(payment).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Отменить незавершённый платёж (created/pending), например чтобы
        оформить подписку на другой тариф вместо зависшего платежа.
        """
        payment = self.get_object()
        if payment.status not in ['created', 'pending']:
            raise ValidationError({'detail': _('Отменить можно только платёж в статусе created или pending')})

        payment.status = 'canceled'
        payment.save()
        return Response(PaymentSerializer(payment).data)

    @action(detail=True, methods=['post'])
    def refund(self, request, pk=None):
        """
        Вернуть деньги гостю за оплаченный сервисный сбор. Пока поддерживается
        только для service_fee (единственный вид платежа, реально проходящий
        через наш эквайринг) — возврат оплаты подписки семантически сложнее
        (нужно ли отзывать уже выданные дни доступа?) и не входил в исходный
        запрос, поэтому явно отклоняется, а не обрабатывается молча неправильно.

        status=refund_pending тоже допустим — это повторная попытка после
        того, как предыдущий вызов не получил success от обработчика (сеть
        подвела/провайдер отказал) — см. Payment.process_refund().
        """
        payment = self.get_object()
        if payment.status not in ('paid', 'refund_pending'):
            raise ValidationError({
                'detail': _('Вернуть можно только оплаченный платёж или повторить незавершённый возврат')
            })
        if payment.payment_type != 'service_fee':
            raise ValidationError({'detail': _('Возврат пока поддерживается только для сервисного сбора')})

        payment.process_refund()
        return Response(PaymentSerializer(payment).data)


class PaymentProviderViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    queryset = PaymentProvider.objects.filter(is_active=True)
    serializer_class = PaymentProviderSerializer