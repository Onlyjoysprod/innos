# core/middleware.py

import re

from django.http import HttpResponse

WIDGET_PATH_RE = re.compile(r'^/api/widget/')


class WidgetCorsMiddleware:
    """
    /api/widget/ — публичный контракт для встраивания на произвольных
    сторонних сайтах (сайты отелей-клиентов), поэтому CORS для него всегда
    открыт полностью, независимо от CORS_ALLOW_ALL_ORIGINS/CORS_ALLOWED_ORIGINS
    (на проде обычно сужены до домена самой React-админки — см.
    CORS_URLS_REGEX в settings.py, который исключает /api/widget/ из-под
    основной политики corsheaders, чтобы эта не мешала той). Виджет не
    использует cookie/сессии (публичные AllowAny-эндпоинты, доступ гостя —
    через guest_access_token в теле/query), поэтому
    Access-Control-Allow-Origin: * здесь ничем не рискует.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not WIDGET_PATH_RE.match(request.path):
            return self.get_response(request)

        if request.method == 'OPTIONS':
            response = HttpResponse()
        else:
            response = self.get_response(request)

        response['Access-Control-Allow-Origin'] = '*'
        response['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
        response['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
        return response
