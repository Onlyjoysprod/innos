#!/bin/bash
# Стартовый скрипт контейнера web: применяет миграции и собирает статику
# перед запуском сервера. Ожидание готовности БД/Redis — забота
# docker-compose (healthcheck + depends_on: condition: service_healthy),
# здесь просто выполняются шаги, которые нельзя пропустить при деплое
# новой версии образа.
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

exec "$@"
