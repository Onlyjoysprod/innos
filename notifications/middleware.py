# notifications/middleware.py
"""
ASGI-middleware для аутентификации WebSocket-подключений через тот же JWT,
что и обычный DRF-эндпоинт (rest_framework_simplejwt.authentication.JWTAuthentication) —
только токен приходит не в заголовке Authorization (браузерный WebSocket не
может выставить кастомные заголовки на хендшейке), а в query-string:

    ws://host/ws/notifications/?token=<access_token>

Суперпользователь, как и в REST (core.permissions.get_effective_owner,
заголовок X-Act-As-User), своего инбокса не имеет — WS-аналог того же
заголовка передаётся тоже через query-string (WS-хендшейк кастомные
заголовки не поддерживает вовсе, не только для токена):

    ws://host/ws/notifications/?token=<access_token>&act_as=<id владельца>

Сам id владельца тут не резолвится (нужен запрос к БД) — просто прокидывается
на scope сырой строкой, резолвит его уже NotificationConsumer.connect().
"""

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import AccessToken


@database_sync_to_async
def _get_user(token):
    from accounts.models import User

    try:
        validated = AccessToken(token)
        return User.objects.get(pk=validated['user_id'])
    except (TokenError, User.DoesNotExist, KeyError):
        return AnonymousUser()


class JwtAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        query_string = scope.get('query_string', b'').decode()
        params = parse_qs(query_string)
        token = params.get('token', [None])[0]
        scope['user'] = await _get_user(token) if token else AnonymousUser()
        scope['act_as_user'] = params.get('act_as', [None])[0]
        return await super().__call__(scope, receive, send)
