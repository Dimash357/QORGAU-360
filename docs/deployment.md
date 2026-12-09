# Развёртывание

Три способа:

| Способ | Для чего | База |
|---|---|---|
| Локально (Linux / macOS / Windows) | разработка, показ на ноутбуке | SQLite |
| Docker Compose | пилот, демонстрационный стенд | PostgreSQL |
| Свой сервер без Docker | если Docker недоступен | PostgreSQL |

## 1. Локально

Нужен Python 3.12. Node.js не нужен: CSS собран и лежит в репозитории.

**Linux / macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(50))"   # вставьте в SECRET_KEY
python manage.py migrate
python manage.py seed_demo        # только при DEBUG=True или DEMO_MODE=True
python manage.py runserver
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1          # если запрещено: Set-ExecutionPolicy -Scope Process Bypass
pip install -r requirements.txt
copy .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(50))"
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

На Windows `gunicorn` установится, но не запустится. Для локального показа достаточно `runserver`.

Фоновые задачи работают внутри веб-процесса (`RUN_WORKER_IN_PROCESS=True`):
- эскалация непринятых обращений;
- повтор уведомлений;
- контроль связи датчиков;
- симуляторы.

Их можно запустить и отдельно: `python manage.py qorgau_worker`.

Чтобы показать с телефона, задайте в `.env` адрес компьютера в сети (`BASE_URL`, `ALLOWED_HOSTS`) и запустите сервер командой `python manage.py runserver 0.0.0.0:8000`.

## 2. Docker Compose

```bash
cp .env.example .env
```

В `.env` задайте:
- `SECRET_KEY`;
- `POSTGRES_PASSWORD`;
- `ALLOWED_HOSTS` (оставьте `localhost` — его использует health check);
- `BASE_URL`.

```bash
docker compose up -d --build
docker compose ps                  # web: healthy
curl http://localhost:8000/healthz
docker compose exec web python manage.py createsuperuser
```

Сервисы:

| Сервис | Что делает |
|---|---|
| `db` | PostgreSQL 16, данные в томе `pgdata` |
| `web` | при запуске `migrate` и `createcachetable`, затем gunicorn (3 процесса × 4 потока) |
| `worker` | ждёт миграций, затем `qorgau_worker` каждые 15 с |

Compose сам задаёт:
- `DEBUG=False`;
- `CACHE_BACKEND=db` — лимиты и состояние фонового процесса общие для всех процессов;
- `RUN_WORKER_IN_PROCESS=False`.

Порт меняется переменной `WEB_PORT`.

**Демо-данные в рабочем режиме не создаются.** `seed_demo` откажется работать без `DEMO_MODE=True`. Для демонстрационного стенда:

```bash
echo "DEMO_MODE=True" >> .env
docker compose up -d
docker compose exec web python manage.py seed_demo
```

Обновление:

```bash
git pull
docker compose up -d --build
```

Миграции применятся сами.

Резервная копия:

```bash
docker compose exec db pg_dump -U qorgau qorgau > backup.sql
```

## 3. HTTPS и обратный прокси

Для любого использования за пределами ноутбука нужен HTTPS (nginx, Caddy, Traefik). В `.env`:

```
BASE_URL=https://qorgau.example.kz
ALLOWED_HOSTS=localhost,qorgau.example.kz
CSRF_TRUSTED_ORIGINS=https://qorgau.example.kz
SECURE_COOKIES=True          # Secure cookies + HSTS, заголовок X-Forwarded-Proto
TRUSTED_PROXY_COUNT=1        # иначе лимиты считают всех посетителей одним IP
FORWARDED_ALLOW_IPS=*        # gunicorn доверяет прокси в сети Docker
```

Прокси должен:
- передавать `Host`, `X-Forwarded-Proto` и добавлять `X-Forwarded-For`;
- перенаправлять http на https (или задайте `SECURE_SSL_REDIRECT=True`).

Пример для nginx:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

PWA (установка на телефон и офлайн-страница) работает только по HTTPS или на `localhost`.

## 4. Свой сервер без Docker (Linux)

```bash
pip install -r requirements.txt
export DEBUG=False CACHE_BACKEND=db RUN_WORKER_IN_PROCESS=False DATABASE_URL=postgres://...
python manage.py migrate
python manage.py createcachetable
python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --threads 4
python manage.py qorgau_worker        # отдельной службой systemd
```

## Переменные окружения

Все переменные с пояснениями — в [`.env.example`](../.env.example). Главные:

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `DEBUG` | False | Только для разработки |
| `SECRET_KEY` | — | Обязателен при `DEBUG=False` |
| `DATABASE_URL` | SQLite | `postgres://user:pass@host:5432/db` |
| `DEMO_MODE` | = DEBUG | Демо-сценарий, симуляторы, `seed_demo` |
| `CACHE_BACKEND` | locmem | `db`, если процессов несколько |
| `RUN_WORKER_IN_PROCESS` | True | Фоновые задачи в веб-процессе |
| `TELEGRAM_BOT_TOKEN` | — | Без него уведомления видны только в системе |
| `OLLAMA_URL` | 127.0.0.1:11434 | Только локальный или LAN-адрес, если нет `AI_ALLOW_REMOTE` |
| `TRUSTED_PROXY_COUNT` | 0 | Число прокси, добавляющих `X-Forwarded-For` |

## Проверка перед запуском пилота

```bash
DEBUG=False python manage.py check --deploy
```

Затем:
- создайте учётные записи сотрудников и укажите им Telegram chat ID;
- загрузите студентов: `python manage.py import_students students.csv`;
- распечатайте QR-коды;
- проведите учебную тревогу.
