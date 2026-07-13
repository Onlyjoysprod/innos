# notifications/services.py
"""
Резолвинг получателей + запись + real-time пуш in-app уведомлений.
Вызывается из тех же точек, что уже отправляют email (bookings/notifications.py),
плюс из payments/models.py и check_subscriptions.py — email и in-app work
параллельно, независимо друг от друга.
"""

from accounts.models import User

from .models import Notification
from .serializers import NotificationSerializer


def _push_realtime(notification):
    """
    Пуш уведомления в WebSocket-группу получателя (см. notifications/consumers.py).
    Если channel layer не настроен — тихо пропускаем: уведомление уже
    сохранено в БД и доступно через обычный REST-инбокс.
    """
    from asgiref.sync import async_to_sync
    from channels.layers import get_channel_layer

    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    async_to_sync(channel_layer.group_send)(
        f'user_{notification.recipient_id}',
        {'type': 'notification.message', 'notification': NotificationSerializer(notification).data},
    )


def _create_and_push(recipient, category, event_type, title, body='', data=None):
    notification = Notification.objects.create(
        recipient=recipient, category=category, event_type=event_type,
        title=title, body=body, data=data or {},
    )
    _push_realtime(notification)
    return notification


def notify_owner(owner, category, event_type, title, body='', data=None):
    """Уведомление владельцу аккаунта — всегда, без ограничений по категориям."""
    return _create_and_push(owner, category, event_type, title, body, data)


def notify_unit_stakeholders(unit, category, event_type, title, body='', data=None):
    """
    Уведомление владельцу юнита плюс тем его менеджерам, которым владелец
    разрешил эту категорию (User.manager_notification_categories) и у
    которых есть доступ к этому юниту — unit.user и get_accessible_units()
    уже реализуют нужную логику владения/доступа (units/models.py,
    accounts/models.py), здесь только фильтрация по категории.
    """
    owner = unit.user
    notify_owner(owner, category, event_type, title, body, data)

    managers = User.objects.filter(account_owner=owner, role='manager', is_active=True)
    for manager in managers:
        if category not in (manager.manager_notification_categories or []):
            continue
        if manager.restrict_to_assigned_locations and not manager.get_accessible_units().filter(pk=unit.pk).exists():
            continue
        _create_and_push(manager, category, event_type, title, body, data)
