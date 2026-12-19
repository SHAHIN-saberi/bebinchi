"""Django settings for ببین‌چی (BebinChi).

Implements PROJECT_SPEC.md §16.4 (configuration), §16.3 (runtime),
§16.9 (accounts/privacy) and C-458 (test configuration).

Every environment variable is read here and nowhere else. The table in
§16.4 is the authority for names, defaults and validation.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parents[3]          # repository root
API_DIR = BASE_DIR / "apps" / "api"
WEB_DIST = BASE_DIR / "apps" / "web" / "dist"

# Runtime data root. In the container this is /var/lib/bbchi (§16.3).
DATA_ROOT = Path(os.environ.get("BBCHI_DATA_ROOT", BASE_DIR / "var"))
DATA_ROOT.mkdir(parents=True, exist_ok=True)


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    raw = os.environ.get(name, "") or ""
    return [item.strip() for item in raw.split(",") if item.strip()]


# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------
DEBUG = _env_bool("BBCHI_DEBUG", False)


def _startup_error(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(2)


# Refuse to start without a secret (§16.4 startup validation, exit code 2).
if DEBUG:
    _startup_error("BBCHI_DEBUG must be false for the local V1 demo. Exit code 2.")

SECRET_KEY = _env("BBCHI_SECRET_KEY")
if not SECRET_KEY:
    _startup_error(
        "BBCHI_SECRET_KEY is required. Set it in .env (see .env.example). Exit code 2."
    )

ALLOWED_HOSTS = _env_list("BBCHI_ALLOWED_HOSTS") or ["*"]
CSRF_TRUSTED_ORIGINS = _env_list("BBCHI_CSRF_TRUSTED_ORIGINS")

APP_PORT = int(_env("APP_PORT", "8000"))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.api.accounts",
    "apps.api.catalog",
    "apps.api.interactions",
    "apps.api.comments",
    "apps.api.recommendations",
    "apps.api.management",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.api.common.middleware.ContentSecurityPolicyMiddleware",
    "apps.api.common.middleware.MaintenanceModeMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "apps.api.common.middleware.AbsoluteSessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# WhiteNoise is used in the container (C-094). It is optional locally so that
# the test suite runs without the production static pipeline installed.
if os.environ.get("BBCHI_WHITENOISE", "0") == "1":
    MIDDLEWARE.insert(2, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "apps.api.config.urls"
WSGI_APPLICATION = "apps.api.config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # `apps/api/templates/` holds the SPA shell that sets the CSRF cookie
        # (C-139); the built Vite bundle is served from WEB_DIST as static.
        "DIRS": [API_DIR / "templates"] + ([WEB_DIST] if WEB_DIST.exists() else []),
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

# --------------------------------------------------------------------------
# Database — SQLite for accounts/consent/sessions/comments (§16.5)
# --------------------------------------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _env("BBCHI_SQLITE_PATH", str(DATA_ROOT / "db" / "db.sqlite3")),
        "OPTIONS": {"timeout": 20},
        "TEST": {"NAME": str(DATA_ROOT / "db" / "test_db.sqlite3")},
    }
}
(DATA_ROOT / "db").mkdir(parents=True, exist_ok=True)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --------------------------------------------------------------------------
# Sessions, CSRF, security headers (§16.9 / C-458)
# --------------------------------------------------------------------------
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = _env_bool("BBCHI_COOKIE_SECURE", False)   # True behind HTTPS
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14                             # 14 days sliding
SESSION_SAVE_EVERY_REQUEST = True                                  # sliding expiry
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_ABSOLUTE_MAX_AGE = 60 * 60 * 24 * 30                       # C-461

CSRF_COOKIE_HTTPONLY = False        # the SPA must read the token
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SECURE = _env_bool("BBCHI_COOKIE_SECURE", False)
CSRF_USE_SESSIONS = False
CSRF_FAILURE_VIEW = "apps.api.common.errors.csrf_failure"

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = 0             # local HTTP only
SECURE_SSL_REDIRECT = _env_bool("BBCHI_SSL_REDIRECT", False)

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Content-Security-Policy applied by ContentSecurityPolicyMiddleware.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

# --------------------------------------------------------------------------
# Localisation — Persian, RTL, Tehran
# --------------------------------------------------------------------------
LANGUAGE_CODE = "fa"
TIME_ZONE = "UTC"                   # storage is UTC (§16.4); display is client-side
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = DATA_ROOT / "static"
# The Vite build directory is the static source: `dist/assets/app.js`,
# `dist/assets/index.css` and `dist/fonts/*`. Collected to STATIC_ROOT in the
# image build and served by WhiteNoise, which is the C-094 decision.
STATICFILES_DIRS = [WEB_DIST] if WEB_DIST.exists() else []
# Django 5.2 removed STATICFILES_STORAGE; the modern switch is STORAGES.
# The manifest storage fingerprints asset names, which is what makes the
# one-year immutable Cache-Control safe.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if os.environ.get("BBCHI_WHITENOISE", "0") == "1"
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}
WHITENOISE_MAX_AGE = 60 * 60 * 24 * 365

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(_env("BBCHI_PHOTO_DIR", str(DATA_ROOT / "profile-photos")))

# --------------------------------------------------------------------------
# Feature flags and thresholds (§16.4, §16.7, §16.8)
# --------------------------------------------------------------------------
MAINTENANCE_FILE = Path(
    _env("BBCHI_MAINTENANCE_FILE", str(DATA_ROOT / "maintenance.flag"))
)
ARCHIVE_DIR = Path(_env("BBCHI_ARCHIVE_DIR", str(DATA_ROOT / "archives")))
ARCHIVE_TTL_SECONDS = int(_env("BBCHI_ARCHIVE_TTL_SECONDS", "3600"))
OMDB_API_KEY = _env("BBCHI_OMDB_API_KEY", "") or ""
NEO4J_URI = _env("BBCHI_NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = _env("BBCHI_NEO4J_USER", "neo4j")
NEO4J_PASSWORD = _env("BBCHI_NEO4J_PASSWORD", "") or ""
if not NEO4J_PASSWORD:
    _startup_error("BBCHI_NEO4J_PASSWORD is required. Exit code 2.")
if not MAINTENANCE_FILE.is_absolute():
    _startup_error("BBCHI_MAINTENANCE_FILE must be an absolute path. Exit code 2.")

TRAIN_SEED = int(_env("BBCHI_TRAIN_SEED", "20261019"))
RECOMMENDER_ENABLED = _env_bool("BBCHI_RECOMMENDER_ENABLED", True)
# C-460/C-176: keeping de-identified history is allowed only while the
# deployment boundary is local-only; flipping this to false forces deletion.
BBCHI_ALLOW_RETENTION = _env_bool("BBCHI_ALLOW_RETENTION", True)
BBCHI_TRUST_PROXY = _env_bool("BBCHI_TRUST_PROXY", False)
PHOTO_MAX_BYTES = int(_env("BBCHI_PHOTO_MAX_BYTES", str(2 * 1024 * 1024)))

RECOMMENDATION_PAGE_SIZE = 10
RECOMMENDATION_MAX_TITLES = 200          # stage-1 candidate pool (C-480)
COMMENT_PAGE_SIZE = 10
COMMENT_MAX_CODE_POINTS = 1000
COMMENT_RATE_LIMIT_PER_DAY = 10
DISPLAY_NAME_MAX_CODE_POINTS = 80

THROTTLE_LOGIN_PER_EMAIL = 15            # C-394
THROTTLE_LOGIN_PER_IP = 60
THROTTLE_REGISTER_PER_IP = 20
THROTTLE_WINDOW_SECONDS = 60 * 15        # failed-login window
THROTTLE_REGISTER_WINDOW_SECONDS = 60 * 60

# --------------------------------------------------------------------------
# Cache — in-process; only throttle counters live here (§16.9)
# --------------------------------------------------------------------------
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "bbchi-throttle",
    }
}

# --------------------------------------------------------------------------
# Django REST Framework
# --------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
    "DEFAULT_PAGINATION_CLASS": None,       # set per view
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # JSON is the only accepted body; multipart exists solely for the photo
    # upload route, where the bytes are the payload (§16.9 C-198).
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "EXCEPTION_HANDLER": "apps.api.common.errors.persian_exception_handler",
}

AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]

# --------------------------------------------------------------------------
# Logging — structured one-line logs, never secrets (§16.3 item 7)
# --------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "line": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}
    },
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "line"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "bbchi": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
