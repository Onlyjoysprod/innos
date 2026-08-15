# email_templates/views.py

from django.utils.translation import gettext_lazy as _
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import ValidationError
from core.permissions import IsOwnerOrReadOnly, HasActiveSubscription, resolve_owner_for_write, get_effective_owner
from .models import EmailTemplate
from .serializers import EmailTemplateSerializer


class EmailTemplateViewSet(viewsets.ModelViewSet):
    queryset = EmailTemplate.objects.none()
    serializer_class = EmailTemplateSerializer
    permission_classes = [IsAuthenticated, IsOwnerOrReadOnly, HasActiveSubscription]

    def get_queryset(self):
        if self.request.user.is_superuser:
            owner = get_effective_owner(self.request)
            return EmailTemplate.objects.filter(user=owner) if owner else EmailTemplate.objects.none()
        return EmailTemplate.objects.filter(user=self.request.user.effective_owner)

    def perform_create(self, serializer):
        """Лимит шаблонов — по тарифу владельца, та же схема, что и max_widgets/max_services."""
        user = resolve_owner_for_write(self.request)
        tariff = user.tariff

        if not tariff:
            raise ValidationError({
                'detail': _('У вас нет активного тарифа. Обратитесь к администратору.')
            })

        template_count = EmailTemplate.objects.filter(user=user).count()
        if template_count >= tariff.max_email_templates:
            raise ValidationError({
                'detail': _(
                    'Вы достигли лимита email-шаблонов по вашему тарифу "%(name)s". Максимум: %(max)s.'
                ) % {'name': tariff.name, 'max': tariff.max_email_templates}
            })

        serializer.save(user=user)
