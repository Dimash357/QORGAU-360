"""Django settings for QORGAU 360.

All environment-specific values come from environment variables
(optionally loaded from a local .env file). See .env.example.
"""

import os
import secrets
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

import warnings

from django.utils.translation import gettext_lazy as _
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
warnings.filterwarnings("ignore", message="No directory at", module="whitenoise.base")
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:  # unset or empty in .env: use the default
        return default
    return value in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def database_from_url(url: str) -> dict:
    """Parse DATABASE_URL (sqlite:///path or postgres://user:pass@host:port/name)."""
    parsed = urlparse(url)
    if parsed.scheme == "sqlite":
        path = parsed.path[1:] if parsed.path.startswith("/") else parsed.path
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / (path or "db.sqlite3")}
    if parsed.scheme in {"postgres", "postgresql"}:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parsed.path.lstrip("/"),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "",
            "PORT": str(parsed.port or ""),
            "CONN_MAX_AGE": 60,
        }
    raise ValueError(f"Unsupported DATABASE_URL scheme: {parsed.scheme}")


DEBUG = env_bool("DEBUG", False)
TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("SECRET_KEY must be set when DEBUG is off. Copy .env.example to .env.")
    # Development only: a fresh key per process, sessions reset on restart.
    SECRET_KEY = secrets.token_urlsafe(50)

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# Public address encoded into QR codes, e.g. http://192.168.1.20:8000
BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.accounts",
    "apps.campus",
    "apps.incidents",
    "apps.notifications",
    "apps.emergency",
    "apps.iot",
    "apps.robots",
    "apps.analytics",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.SessionEpochMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.worker.InProcessWorkerMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.emergency.context_processors.emergency",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": database_from_url(os.environ.get("DATABASE_URL", "sqlite:///db.sqlite3"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "incidents:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Rate limits and the worker heartbeat live in the cache. One process (local run): memory is enough.
# Several processes (gunicorn workers + a worker container): CACHE_BACKEND=db shares it through
# the database (table created by `manage.py createcachetable`, done by the Docker entrypoint).
CACHE_BACKEND = os.environ.get("CACHE_BACKEND", "locmem")
if CACHE_BACKEND == "db" and not TESTING:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "qorgau_cache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "qorgau"}}

# Internationalisation. All strings go through gettext; to enable Kazakh and
# English, add ("kk", _("Қазақша")) and ("en", _("English")) here and compile
# translations into locale/. Until then the browser language is ignored.
LANGUAGE_CODE = "ru"
LANGUAGES = [("ru", _("Русский"))]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Asia/Almaty"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# Serve static files straight from STATICFILES_DIRS, so a local demo with
# DEBUG=False works without collectstatic.
WHITENOISE_USE_FINDERS = True
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# Security
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 12
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_COOKIES = env_bool("SECURE_COOKIES", not DEBUG and BASE_URL.startswith("https://"))
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES
if SECURE_COOKIES:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
# Usually the reverse proxy redirects http -> https; set this if it does not.
# The container health check calls /healthz over plain http, so it is exempt.
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]

# Incident workflow
ACCEPT_DEADLINE_SECONDS = int(os.environ.get("ACCEPT_DEADLINE_SECONDS", "120"))
REPORT_RATE_LIMIT = int(os.environ.get("REPORT_RATE_LIMIT", "10"))  # reports per IP per window
REPORT_RATE_WINDOW = int(os.environ.get("REPORT_RATE_WINDOW", "600"))
# Reports without an account: allowed in an emergency, with a stricter limit per IP.
GUEST_REPORTS_ENABLED = env_bool("GUEST_REPORTS_ENABLED", True)
GUEST_REPORT_RATE_LIMIT = int(os.environ.get("GUEST_REPORT_RATE_LIMIT", "3"))
# Reports of the same category from the same zone within this window are marked as possible repeats.
RELATED_WINDOW_SECONDS = int(os.environ.get("RELATED_WINDOW_SECONDS", "900"))
# Reverse proxies in front of the app that append X-Forwarded-For (0 = use REMOTE_ADDR).
# Without this, behind nginx every visitor shares the proxy's address in rate limits.
TRUSTED_PROXY_COUNT = int(os.environ.get("TRUSTED_PROXY_COUNT", "0"))
LOGIN_RATE_LIMIT = 5
LOGIN_RATE_WINDOW = 900

# Reporting requires a student account; the login is remembered on the phone.
STUDENT_SESSION_AGE = 60 * 60 * 24 * 180

# Seconds the police officer may stay silent before dispatchers are alerted.
POLICE_ACK_DEADLINE_SECONDS = int(os.environ.get("POLICE_ACK_DEADLINE_SECONDS", "120"))

# Robot dispatch is a simulator: seconds until a sent robot counts as arrived.
ROBOT_SIM_TRAVEL_SECONDS = int(os.environ.get("ROBOT_SIM_TRAVEL_SECONDS", "30"))

# Priority suggestion by a local Ollama model. Keep the URL local: descriptions are sent to it.
AI_PRIORITY = env_bool("AI_PRIORITY", True) and not TESTING
AI_ASYNC = True
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b")
OLLAMA_TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "60"))
# Keyword triage (ru/kk/en) that works without any model; also the fallback when Ollama is off.
AI_RULES = env_bool("AI_RULES", True)
# Descriptions are sent only to a model on this machine or LAN unless this is set.
AI_ALLOW_REMOTE = env_bool("AI_ALLOW_REMOTE", False)

# Background worker. In Docker it runs as its own service (python manage.py qorgau_worker)
# and RUN_WORKER_IN_PROCESS=0; for a simple local run the web process starts it itself.
RUN_WORKER_IN_PROCESS = env_bool("RUN_WORKER_IN_PROCESS", True) and not TESTING
WORKER_INTERVAL_SECONDS = float(os.environ.get("WORKER_INTERVAL_SECONDS", "15"))
WORKER_JOBS = [
    "apps.incidents.services.escalate_overdue_incidents",
    "apps.incidents.services.escalate_silent_police",
    "apps.notifications.services.retry_failed_notifications",
    "apps.iot.simulator.tick",
    "apps.iot.services.detect_offline_devices",
]

# Robots are switched off for this release: models stay (inactive), pages and API answer 404.
ROBOTS_ENABLED = env_bool("ROBOTS_ENABLED", False)
if ROBOTS_ENABLED:
    WORKER_JOBS.append("apps.robots.services.tick")
# Manual control through the robot bridge (robot_bridge/).
# Movement older than this is ignored and the bridge stops the robot.
ROBOT_TELEOP_TTL_MS = int(os.environ.get("ROBOT_TELEOP_TTL_MS", "600"))
# The bridge counts as online when it reported within this many seconds.
ROBOT_ONLINE_SECONDS = int(os.environ.get("ROBOT_ONLINE_SECONDS", "10"))
# A control session ends when the operator page is silent this long.
ROBOT_SESSION_IDLE_SECONDS = int(os.environ.get("ROBOT_SESSION_IDLE_SECONDS", "20"))
# Bridge API requests per minute per robot (it polls ~10/s and sends camera frames).
ROBOT_RATE_LIMIT_PER_MINUTE = int(os.environ.get("ROBOT_RATE_LIMIT_PER_MINUTE", "3000"))

# Demo mode: demo data, the scenario page and the IoT simulator. Never on in production
# unless explicitly enabled for a public demo stand.
DEMO_MODE = env_bool("DEMO_MODE", DEBUG)

# IoT: a device is offline when silent for this long; device API request limit per minute.
IOT_OFFLINE_SECONDS = int(os.environ.get("IOT_OFFLINE_SECONDS", "90"))
IOT_RATE_LIMIT_PER_MINUTE = int(os.environ.get("IOT_RATE_LIMIT_PER_MINUTE", "120"))

# Telegram notifications (optional)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_TIMEOUT = 5
TELEGRAM_SEND_ASYNC = env_bool("TELEGRAM_SEND_ASYNC", True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {
        "qorgau": {
            "handlers": ["console"],
            "level": "CRITICAL" if TESTING else os.environ.get("LOG_LEVEL", "INFO"),
        }
    },
}
