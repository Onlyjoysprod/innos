#!/bin/bash
# Стартовый скрипт контейнера web/celery-worker/celery-beat: чинит
# владельца media/ (Docker создаёт смонтированный volume от root:root при
# первом запуске — build-time chown в Dockerfile тут не действует, том
# накладывается уже во время старта контейнера, каждый раз), применяет
# миграции и собирает статику перед запуском сервера. Ожидание готовности
# БД/Redis — забота docker-compose (healthcheck + depends_on:
# condition: service_healthy), здесь только шаги, которые нельзя
# пропустить при деплое новой версии образа.
#
# Сам скрипт стартует от root (см. Dockerfile — USER appuser намеренно не
# выставлен), но реальная работа и финальный процесс — всегда от appuser
# через gosu, root тут только чтобы поправить права на volume.
set -e

mkdir -p /app/media
chown appuser:appuser /app/media

echo "Applying database migrations..."
gosu appuser python manage.py migrate --noinput

echo "Collecting static files..."
gosu appuser python manage.py collectstatic --noinput

exec gosu appuser "$@"
