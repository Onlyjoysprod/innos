# notifications/consumers.py

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """
    Только сервер -> клиент: пуш готовых уведомлений (см. notifications/services.py
    _push_realtime). Мутации (mark_read и т.п.) остаются через REST — не
    дублируем валидацию в двух протоколах.
    """

    async def connect(self):
        user = self.scope.get('user')
        if not user or not user.is_authenticated:
            await self.close()
            return

        target_id = user.id
        if user.is_superuser:
            act_as_id = self.scope.get('act_as_user')
            if act_as_id:
                # Как и REST X-Act-As-User (core.permissions.get_effective_owner) —
                # невалидный id владельца обрывает подключение, а не тихо
                # оставляет суперпользователя в его собственной (бесполезной,
                # туда ничего не пушится) группе.
                owner = await self._resolve_act_as_owner(act_as_id)
                if owner is None:
                    await self.close()
                    return
                target_id = owner.id
            # Без act_as — суперпользователь подключается к своей группе,
            # как и раньше: она никогда ничего не получает (уведомления
            # адресуются только владельцам/менеджерам), но это не ошибка —
            # тот же "ничего не видно" REST-контракт get_effective_owner()
            # без заголовка, просто в WS-варианте это idle-соединение, а не
            # пустой список.

        self.group_name = f'user_{target_id}'
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    @database_sync_to_async
    def _resolve_act_as_owner(self, act_as_id):
        from accounts.models import User

        try:
            return User.objects.filter(account_owner__isnull=True).get(pk=act_as_id)
        except (User.DoesNotExist, ValueError, TypeError):
            return None

    async def disconnect(self, close_code):
        if hasattr(self, 'group_name'):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def notification_message(self, event):
        await self.send_json(event['notification'])
