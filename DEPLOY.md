# Деплой (VPS + Docker)

Коротко: `docker compose up -d --build` на VPS с Docker и предварительно
заполненным `.env`. Поднимается весь стек: backend (Django + daphne, ASGI —
HTTP и WebSocket на одном порту) с PostgreSQL, Redis и Celery
(`celery-worker` + `celery-beat`, на том же образе, что и `web`), оба
React-SPA (`admin_web`/`widget_web`, монорепо `innos_react` — см. ниже) и
`caddy` — единственная точка входа снаружи, сам получает и продлевает
Let's Encrypt сертификаты.

**Предполагается, что `innos` и `innos_react` склонированы РЯДОМ** —
`docker-compose.yml` ссылается на фронтенд как `../innos_react`.

## Первый деплой

1. На VPS: установить Docker + Docker Compose plugin (`docker compose version`
   должен работать), открыть 80/443 в firewall.
2. Склонировать рядом оба репозитория: `innos` и `innos_react`.
3. Купить/выбрать домен, добавить A-записи `api.`, `app.`, `widget.` → IP VPS
   (без этого `caddy` не сможет выпустить сертификаты).
4. В `innos/`: `cp .env.docker.example .env` и заполнить реальными значениями
   (`DOMAIN`, пароль БД, SMTP, `SECRET_KEY` — сгенерировать новый, не
   использовать значение из dev; например
   `python -c "import secrets; print(secrets.token_urlsafe(50))"`).
5. `docker compose up -d --build` (из `innos/`).
6. Проверить: `https://app.<domain>` открывается и логинится,
   `https://api.<domain>/api/v1/utils/ping/` → `{"message":"pong"}`,
   `https://widget.<domain>` отдаёт виджет.
7. Создать суперпользователя: `docker compose exec web python manage.py createsuperuser`.
8. Наполнить справочники (тарифы/платёжные провайдеры — без этого не
   заработает регистрация/пробный тариф): `docker compose exec web python manage.py seed_all`.

Миграции и `collectstatic` выполняются автоматически при каждом старте
контейнера `web` (см. `docker-entrypoint.sh`) — отдельно их запускать не
нужно.

## Фронтенд (`innos_react`)

`admin_web`/`widget_web` — Vite-SPA монорепо `innos_react`, собираются
внутри Docker (`Dockerfile.frontend`, multi-stage: `node` → статика,
раздаётся через `caddy` внутри самого образа). `VITE_API_BASE_URL`
зашивается в бандл на этапе сборки (build arg в `docker-compose.yml`,
`https://api.${DOMAIN}`) — это build-time значение, поменять после сборки
без пересборки образа нельзя.

При обновлении фронтенда (`git pull` в `innos_react`) нужен пересобранный
образ — `docker compose build admin_web widget_web && docker compose up -d`
из `innos/` (см. также «Обновление до новой версии» ниже).

## Обновление до новой версии

```
git pull                                    # в innos/
git -C ../innos_react pull                  # и в innos_react/
docker compose up -d --build
```

Старые контейнеры останавливаются, новые — стартуют с применением свежих
миграций (`web`) и пересобранной статикой фронтов. `db`/`redis` не
пересоздаются (данные в именованных volume'ах `postgres_data`/`redis_data`
сохраняются), `caddy` не трогает уже выпущенные сертификаты (том
`caddy_data`).

## Reverse-proxy / HTTPS

Единственная точка входа снаружи — сервис `caddy` (`caddy:2-alpine`),
слушает 80/443 и сам получает/продлевает Let's Encrypt сертификаты по
`DOMAIN` из `.env` (никакого ручного certbot/webroot) — конфиг в
`Caddyfile` в этом же репозитории. Внутри compose-сети проксирует:
`api.$DOMAIN` → `web:8000`, `app.$DOMAIN` → `admin_web:80`,
`widget.$DOMAIN` → `widget_web:80`. `web` наружу больше не публикуется
напрямую (раньше был `ports: 8000:8000` — убрано, единственный вход теперь
через `caddy`).

`SECURE_PROXY_SSL_HEADER` уже настроен в `innos/settings.py` под работу за
таким прокси — `SECURE_SSL_REDIRECT=True` можно ставить сразу, редирект-петли
не будет. После того как https подтверждённо стабильно работает — поднять
`SECURE_HSTS_SECONDS` в `.env` (например, `31536000`).

Статика (`/static/`) и загруженные файлы (`/media/`) по-прежнему отдаются
самим Django-процессом (WhiteNoise и `django.views.static.serve`
соответственно), `caddy` их не трогает — отдельный `location` под них не
нужен, MVP-компромисс, см. комментарий в `innos/urls.py`. Понадобится
только при заметном трафике/объёме файлов — тогда можно перенести
`/media/` на S3-совместимое хранилище, не трогая остальной код.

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
