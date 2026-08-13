# accounts/cookies.py
#
# Refresh-токен теперь ходит только в httpOnly cookie — недоступен для JS на
# странице (снижает риск кражи через XSS), в отличие от access, которым
# фронт управляет сам (см. accounts/serializers.py, accounts/views.py).

from django.conf import settings

REFRESH_COOKIE_NAME = 'refresh_token'
# Не '/', чтобы cookie не улетала на каждый запрос API без необходимости —
# нужна только там, где реально читается (login/refresh/logout).
REFRESH_COOKIE_PATH = '/api/v1/'


def set_refresh_cookie(response, token, remember_me):
    """
    remember_me=False -> session cookie (без max_age, браузер сам сотрёт при
    закрытии) поверх и так короткого (см. SIMPLE_JWT) срока жизни самого JWT.
    remember_me=True -> персистентная cookie на AUTH_REMEMBER_ME_REFRESH_DAYS,
    синхронно с сроком жизни токена, который в неё положен.
    """
    max_age = settings.AUTH_REMEMBER_ME_REFRESH_DAYS * 24 * 60 * 60 if remember_me else None
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite='Lax',
        path=REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response):
    response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH)
