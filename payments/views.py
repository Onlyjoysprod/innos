# payments/views.py

from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from .models import Payment, PaymentProvider
from .serializers import PaymentSerializer, PaymentCreateSerializer, PaymentProviderSerializer


class PaymentViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]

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


class PaymentProviderViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    queryset = PaymentProvider.objects.filter(is_active=True)
    serializer_class = PaymentProviderSerializer