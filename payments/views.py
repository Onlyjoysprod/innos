# payments/views.py

from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
from .models import Payment, PaymentProvider
from .serializers import PaymentSerializer, PaymentCreateSerializer, PaymentProviderSerializer
from .filters_api import PaymentFilter


class PaymentViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_class = PaymentFilter

    def get_serializer_class(self):
        if self.action == 'create':
            return PaymentCreateSerializer
        return PaymentSerializer

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Payment.objects.none()
        user = self.request.user
        if user.is_superuser:
            return Payment.objects.all()
        return Payment.objects.filter(user=user)
    
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = serializer.save()
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        """Повторно создать платёж у провайдера (если статус created или failed)."""
        payment = self.get_object()
        if payment.status not in ['created', 'failed']:
            raise ValidationError("Платёж нельзя повторить в текущем статусе")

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
            raise ValidationError({'detail': 'Отменить можно только платёж в статусе created или pending'})

        payment.status = 'canceled'
        payment.save()
        return Response(PaymentSerializer(payment).data)


class PaymentProviderViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    queryset = PaymentProvider.objects.filter(is_active=True)
    serializer_class = PaymentProviderSerializer