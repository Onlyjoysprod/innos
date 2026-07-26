# Деплой (VPS + Docker)

Коротко: `docker compose up -d --build` на VPS с Docker и предварительно
заполненным `.env`. Приложение (Django + daphne, ASGI — HTTP и WebSocket
на одном порту) поднимается вместе с PostgreSQL, Redis и Celery
(`celery-worker` + `celery-beat`, на том же образе, что и `web`) в
отдельных контейнерах.

## Первый деплой

1. На VPS: установить Docker + Docker Compose plugin (`docker compose version`
   должен работать).
2. Склонировать репозиторий.
3. `cp .env.docker.example .env` и заполнить реальными значениями (домены,
   пароль БД, SMTP, `SECRET_KEY` — сгенерировать новый, не использовать
   значение из dev; например `python -c "import secrets; print(secrets.token_urlsafe(50))"`).
4. `docker compose up -d --build`.
5. Проверить: контейнер `web` должен пройти healthcheck (`docker compose ps`),
   `curl https://api.yourdomain.com/api/v1/utils/ping/` → `{"message":"pong"}`.
6. Создать суперпользователя: `docker compose exec web python manage.py createsuperuser`.

Миграции и `collectstatic` выполняются автоматически при каждом старте
контейнера `web` (см. `docker-entrypoint.sh`) — отдельно их запускать не
нужно.

## Обновление до новой версии

```
git pull
docker compose up -d --build
```

Старый контейнер `web` останавливается, новый — стартует с применением
свежих миграций. `db`/`redis` не пересоздаются (данные в именованных
volume'ах `postgres_data`/`redis_data` сохраняются).

## Reverse-proxy / HTTPS

`docker-compose.yml` публикует `web` на порту 8000 без TLS — перед ним
нужен nginx (или другой reverse-proxy) с сертификатом (например, Let's
Encrypt/certbot), который:
- терминирует https и проксирует на `http://127.0.0.1:8000`;
- прокидывает заголовок `X-Forwarded-Proto` — без него Django (за счёт
  `SECURE_PROXY_SSL_HEADER`, уже настроен в `innos/settings.py`) не поймёт,
  что соединение снаружи защищено, и `SECURE_SSL_REDIRECT` уйдёт в
  бесконечный редирект.

После того как https подтверждённо стабильно работает — поднять
`SECURE_HSTS_SECONDS` в `.env` (например, `31536000`).

Статика (`/static/`) и загруженные файлы (`/media/`) отдаются самим
Django-процессом (WhiteNoise и `django.views.static.serve` соответственно)
— отдельный nginx `location` под них для MVP не обязателен, всё работает
через один порт 8000. Понадобится только при заметном трафике/объёме
файлов — тогда можно перенести `/media/` на nginx (том `media` общий с
хостом) или на S3-совместимое хранилище, не трогая остальной код.

## Периодические задачи (Celery Beat)

`celery-beat` по расписанию из `CELERY_BEAT_SCHEDULE` (`innos/settings.py`)
ставит в очередь задачи, которые выполняет `celery-worker` — сейчас это
`expire_unpaid_bookings` (каждые 5 минут), `complete_past_bookings` и
`check_subscriptions` (раз в сутки, 03:00 по `TIME_ZONE`). Оба сервиса
разворачиваются автоматически вместе с `web` — отдельно ничего настраивать
не нужно. Логи — `docker compose logs -f celery-worker celery-beat`.

## Бэкапы

`postgres_data` — единственный по-настоящему критичный volume (плюс
`media` — загруженные фото). Бэкапить `pg_dump` регулярно отдельным cron
на хосте — сам docker-compose бэкапы не делает.

## Переменные окружения

Полный список и назначение — см. `.env.docker.example` (прод-профиль) и
`.env.example` (dev-профиль). `DB_HOST`/`REDIS_URL` переопределяются
`docker-compose.yml` автоматически (сервисы `db`/`redis` вместо
`localhost`) — трогать их в `.env` не нужно.
