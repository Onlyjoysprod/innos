"""
ASGI config for innos project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'innos.settings')

django_asgi_app = get_asgi_application()

# Импорт после get_asgi_application() — до неё приложения ещё не готовы
# (django.setup() происходит внутри get_asgi_application()), а routing.py
# импортирует consumers.py, которому нужны готовые модели.
from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402

from notifications.middleware import JwtAuthMiddleware  # noqa: E402
from notifications.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': JwtAuthMiddleware(URLRouter(websocket_urlpatterns)),
})
