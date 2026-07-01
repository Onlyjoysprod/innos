# accounts/throttles.py

from rest_framework.throttling import AnonRateThrottle


class RegisterThrottle(AnonRateThrottle):
    """Ограничение на регистрацию: 3 попытки в час с одного IP"""
    scope = 'register'

    def get_cache_key(self, request, view):
        # Используем IP-адрес как ключ
        return self.get_ident(request)