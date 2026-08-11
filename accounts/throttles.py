# accounts/throttles.py

from rest_framework.throttling import AnonRateThrottle


class RegisterThrottle(AnonRateThrottle):
    """Ограничение на регистрацию: 3 попытки в час с одного IP"""
    scope = 'register'

    def get_cache_key(self, request, view):
        # Используем IP-адрес как ключ
        return self.get_ident(request)


class ResendConfirmationThrottle(AnonRateThrottle):
    """Ограничение на перевыпуск ссылки подтверждения: 3 попытки в час с одного IP"""
    scope = 'resend_confirmation'

    def get_cache_key(self, request, view):
        return self.get_ident(request)


class PasswordResetThrottle(AnonRateThrottle):
    """
    Ограничение на запрос сброса пароля: 3 попытки в час с одного IP — тот
    же лимит, что и у перевыпуска ссылки подтверждения (раньше здесь
    действовал только общий anon-лимит 30/мин, см. security-аудит
    2026-08-11 — сброс пароля чувствительнее, чем подтверждение email,
    заслуживает как минимум такой же узкий лимит).
    """
    scope = 'password_reset'

    def get_cache_key(self, request, view):
        return self.get_ident(request)