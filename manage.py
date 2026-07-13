#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys

# На Windows консоль по умолчанию использует локальную кодовую страницу
# (напр. cp1251), которая не содержит ни эмодзи, ни даже знак ₽ — любой
# print()/self.stdout.write() с такими символами падает с UnicodeEncodeError.
# Принудительно переключаем stdout/stderr на UTF-8, чтобы не охотиться за
# отдельными символами по всему проекту.
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'innos.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
