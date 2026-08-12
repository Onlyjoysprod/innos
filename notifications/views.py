# notifications/views.py

from django.utils import timezone
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend

from core.permissions import HasActiveSubscription, get_effective_owner
from .models import Notification
from .serializers import NotificationSerializer


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """Личный инбокс текущего пользователя (владельца или менеджера) — см. notifications/services.py."""
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated, HasActiveSubscription]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['is_read', 'category']

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Notification.objects.none()
        user = self.request.user
        # Менеджер видит СВОЙ инбокс (recipient=менеджер) — get_effective_owner()
        # тут не подходит, он вернул бы владельца аккаунта менеджера, а не
        # самого менеджера. Суперпользователь же своего инбокса не имеет
        # вовсе — только через X-Act-As-User, инбокс того владельца.
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Notification.objects.filter(recipient=owner) if owner else Notification.objects.none()
        return Notification.objects.filter(recipient=user)

    @extend_schema(responses={200: inline_serializer('NotificationUnreadCountResponse', {
        'count': serializers.IntegerField(),
    })})
    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        return Response({'count': self.get_queryset().filter(is_read=False).count()})

    @action(detail=True, methods=['post'], url_path='mark-read')
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        notification.mark_read()
        return Response(NotificationSerializer(notification).data)

    @extend_schema(responses={200: inline_serializer('NotificationMarkAllReadResponse', {
        'updated': serializers.IntegerField(),
    })})
    @action(detail=False, methods=['post'], url_path='mark-all-read')
    def mark_all_read(self, request):
        updated = self.get_queryset().filter(is_read=False).update(is_read=True, read_at=timezone.now())
        return Response({'updated': updated})
