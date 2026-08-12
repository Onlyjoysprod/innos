# syntax=docker/dockerfile:1

# --- Стадия сборки зависимостей ---
# Отдельная стадия с build-essential/libjpeg-dev/zlib1g-dev — на случай,
# если на момент установки для какого-то пакета (чаще всего Pillow) ещё
# нет готового wheel под конкретную версию Python/платформу и pip будет
# собирать его из исходников. Финальный образ эти инструменты уже не тащит.
FROM python:3.14.4-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libjpeg-dev \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt


# --- Финальный образ ---
FROM python:3.14.4-slim

# Непривилегированный пользователь — процесс не должен работать от root.
RUN useradd --create-home --shell /bin/bash appuser

WORKDIR /app

# libpq5 — рантайм-библиотека для psycopg2 (libpq-dev для сборки уже не
# нужен, сборка была в стадии builder). curl — для healthcheck ниже.
# gosu — чтобы entrypoint мог стартовать от root (нужно чинить владельца
# смонтированного volume, см. docker-entrypoint.sh) и корректно передать
# управление финальному процессу от appuser, не теряя PID 1/обработку
# сигналов, как это было бы с su/sudo.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    gosu \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local

ENV PATH=/home/appuser/.local/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY --chown=appuser:appuser . .
# git не сохранил исполняемый бит у docker-entrypoint.sh (100644 в индексе) —
# без явного chmod здесь контейнер падает при старте: "permission denied".
RUN chmod +x docker-entrypoint.sh
# Саму директорию /app создал ещё root (WORKDIR выше, до USER appuser) —
# COPY --chown красит только скопированное содержимое, а не родительскую
# папку. Без этого appuser не может создать в /app новые поддиректории
# (staticfiles/ при collectstatic, media/ при первой загрузке файла) —
# PermissionError при старте контейнера.
RUN chown appuser:appuser /app

# USER appuser НЕ выставляем — контейнер стартует от root, entrypoint сам
# чинит владельца смонтированного volume media/ (Docker создаёт его
# root:root при первом запуске, --chown на этапе сборки образа тут не
# помогает, том монтируется поверх уже во время старта контейнера) и
# передаёт управление финальному процессу через gosu appuser. Сам
# Django/daphne/celery в итоге всё равно работает от appuser, не от root.

EXPOSE 8000

# Ждёт БД, чинит владельца media/, применяет миграции, собирает статику —
# см. сам файл.
ENTRYPOINT ["/app/docker-entrypoint.sh"]

# daphne — уже используется в проекте для ASGI (WebSocket-уведомления,
# см. innos/settings.py INSTALLED_APPS), поэтому отдельный gunicorn/uvicorn
# не нужен: один и тот же сервер обслуживает и обычные HTTP-запросы, и
# ws://.../ws/notifications/.
CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "innos.asgi:application"]
