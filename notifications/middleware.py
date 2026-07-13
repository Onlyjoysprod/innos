# notifications/middleware.py
"""
ASGI-middleware для аутентификации WebSocket-подключений через тот же JWT,
что и обычный DRF-эндпоинт (rest_framework_simplejwt.authentication.JWTAuthentication) —
только токен приходит не в заголовке Authorization (браузерный WebSocket не
может выставить кастомные заголовки на хендшейке), а в query-string:

    ws://host/ws/notifications/?token=<access_token>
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
        token = parse_qs(query_string).get('token', [None])[0]
        scope['user'] = await _get_user(token) if token else AnonymousUser()
        return await super().__call__(scope, receive, send)
