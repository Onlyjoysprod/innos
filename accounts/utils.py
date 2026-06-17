from axes.models import AccessAttempt


def get_user_attempts(request, username):
    """
    Получить количество неудачных попыток для пользователя
    """
    ip = request.META.get('REMOTE_ADDR')
    attempt = AccessAttempt.objects.filter(
        username=username,
        ip_address=ip
    ).first()

    if attempt:
        return attempt.failures_since_start
    return 0


def reset_attempts(request, username):
    """
    Сбросить счётчик после успешного входа
    """
    ip = request.META.get('REMOTE_ADDR')
    AccessAttempt.objects.filter(
        username=username,
        ip_address=ip
    ).delete()