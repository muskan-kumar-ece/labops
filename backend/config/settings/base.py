"""Base Django settings for the LabOps modular monolith."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def get_env_bool(name: str, default: bool = False) -> bool:
    """Parse boolean environment variable safely."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_env_int(name: str, default: int) -> int:
    """Parse integer environment variable."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def get_env_list(name: str, default: list[str] | None = None) -> list[str]:
    """Parse comma-separated environment list cleanly."""
    raw = os.environ.get(name)
    if raw is None:
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


LABOPS_ENVIRONMENT = os.environ.get("LABOPS_ENVIRONMENT", "local")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
DEBUG = get_env_bool("DJANGO_DEBUG", default=False)

ALLOWED_HOSTS = get_env_list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = get_env_list("CSRF_TRUSTED_ORIGINS", default=[])
CORS_ALLOWED_ORIGINS = get_env_list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "corsheaders",
    "django_filters",
    # Shared Core Foundation (Layer 0 -> 1)
    "apps.core.apps.CoreConfig",
    "apps.audit.apps.AuditConfig",
    "apps.outbox.apps.OutboxConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.organizations.apps.OrganizationsConfig",
    "apps.permissions.apps.PermissionsConfig",
    "apps.documents.apps.DocumentsConfig",
    "apps.subscriptions.apps.SubscriptionsConfig",
    "apps.billing.apps.BillingConfig",
    # Operational Modules (Layer 2)
    "apps.researchops.apps.ResearchOpsConfig",
    "apps.labops.apps.LabOpsConfig",
    "apps.industryops.apps.IndustryOpsConfig",
    # Cross-Cutting & Control Plane (Layer 3 -> 4)
    "apps.notifications.apps.NotificationsConfig",
    "apps.analytics.apps.AnalyticsConfig",
    "apps.reports.apps.ReportsConfig",
    "apps.integrations.apps.IntegrationsConfig",
    "apps.platform_admin.apps.PlatformAdminConfig",
]

MIDDLEWARE = [
    "apps.core.middleware.RequestIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.ClientTenantHeaderRejectMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# PostgreSQL 16 Role Separation (ENVIRONMENT_CONFIGURATION.md §1.3, ADR-005)
# SQLite is strictly prohibited across CI and runtime environments.
_IS_MIGRATION_JOB = get_env_bool("LABOPS_MIGRATION_JOB", default=False)
_DEFAULT_DB_USER = (
    os.environ.get("DATABASE_MIGRATOR_USER", "")
    if _IS_MIGRATION_JOB and os.environ.get("DATABASE_MIGRATOR_USER")
    else os.environ.get("DATABASE_APP_USER", "labops_app")
)
_DEFAULT_DB_PASSWORD = (
    os.environ.get("DATABASE_MIGRATOR_PASSWORD", "")
    if _IS_MIGRATION_JOB and os.environ.get("DATABASE_MIGRATOR_USER")
    else os.environ.get("DATABASE_APP_PASSWORD", "")
)
_DB_HOST = os.environ.get("DATABASE_HOST", "localhost")
_DB_PORT = os.environ.get("DATABASE_PORT", "5432")
_DB_NAME = os.environ.get("DATABASE_NAME", "labops_dev")
_DB_SSL_MODE = os.environ.get("DATABASE_SSL_MODE", "prefer")
_DB_CONN_MAX_AGE = get_env_int("DATABASE_CONN_MAX_AGE", 0)
_DB_CONNECT_TIMEOUT = get_env_int("DATABASE_CONNECT_TIMEOUT", 5)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _DB_NAME,
        "USER": _DEFAULT_DB_USER,
        "PASSWORD": _DEFAULT_DB_PASSWORD,
        "HOST": _DB_HOST,
        "PORT": _DB_PORT,
        "CONN_MAX_AGE": _DB_CONN_MAX_AGE,
        "OPTIONS": {"sslmode": _DB_SSL_MODE, "connect_timeout": _DB_CONNECT_TIMEOUT},
    },
    "platform_admin": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _DB_NAME,
        "USER": os.environ.get("DATABASE_ADMIN_USER", "labops_platform_admin"),
        "PASSWORD": os.environ.get("DATABASE_ADMIN_PASSWORD", ""),
        "HOST": _DB_HOST,
        "PORT": _DB_PORT,
        "CONN_MAX_AGE": _DB_CONN_MAX_AGE,
        "OPTIONS": {"sslmode": _DB_SSL_MODE, "connect_timeout": _DB_CONNECT_TIMEOUT},
    },
}

DATABASE_ROUTERS = ["config.db_routers.PlatformControlPlaneRouter"]

# Password Hashing (AUTHENTICATION_AUTHORIZATION.md §2)
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

_SIMILARITY_VALIDATOR = (
    "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": _SIMILARITY_VALIDATOR},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Cookies, Auth & Security Configurable Defaults (GOV-016/017/019 Pending Review)
COOKIE_SECURE = get_env_bool("COOKIE_SECURE", default=True)
COOKIE_SAMESITE = os.environ.get("COOKIE_SAMESITE", "Lax")
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = COOKIE_SECURE
SESSION_COOKIE_SAMESITE = COOKIE_SAMESITE
CSRF_COOKIE_SECURE = COOKIE_SECURE
CSRF_COOKIE_SAMESITE = COOKIE_SAMESITE
CSRF_HEADER_NAME = "HTTP_X_CSRFTOKEN"

JWT_SIGNING_ALGORITHM = os.environ.get("JWT_SIGNING_ALGORITHM", "HS256")
JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY", "")
AUTH_ACCESS_TOKEN_TTL_MINUTES = get_env_int("AUTH_ACCESS_TOKEN_TTL_MINUTES", 15)
AUTH_REFRESH_TOKEN_TTL_DAYS = get_env_int("AUTH_REFRESH_TOKEN_TTL_DAYS", 7)
MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY", "")
DEFAULT_GRACE_PERIOD_DAYS = get_env_int("DEFAULT_GRACE_PERIOD_DAYS", 15)

# Redis & Celery (Cache DB /0 vs Broker DB /1 per ENV_CONFIG §1.4)
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_DEFAULT_QUEUE = "outbox"
CELERY_TASK_QUEUES = {
    "outbox": {"exchange": "outbox", "routing_key": "outbox"},
    "notifications": {"exchange": "notifications", "routing_key": "notifications"},
    "imports_exports": {
        "exchange": "imports_exports",
        "routing_key": "imports_exports",
    },
    "scheduled": {"exchange": "scheduled", "routing_key": "scheduled"},
}

# Private S3 Storage & Malware Scan Flags
S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "")
S3_REGION = os.environ.get("S3_REGION", "ap-south-1")
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "")
CLAMAV_HOST = os.environ.get("CLAMAV_HOST", "")
MALWARE_SCAN_ENABLED = get_env_bool("MALWARE_SCAN_ENABLED", default=False)

DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB

# Security Headers
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# Django REST Framework (Default-Deny + Standard Error Envelope + OpenAPI v1)
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.LabOpsPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.core.exceptions.labops_exception_handler",
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
}

SPECTACULAR_SETTINGS = {
    "TITLE": "LabOps API",
    "DESCRIPTION": (
        "Unified Institutional Operations & Innovation Platform REST API "
        "(LabOps, ResearchOps, IndustryOps)."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# Structured Logging with Redaction (CODING_STANDARDS §1, SECURITY_SPEC §26)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "sensitive_redaction": {
            "()": "apps.core.logging.SensitiveDataRedactionFilter",
        },
        "request_context": {
            "()": "apps.core.logging.RequestContextLogFilter",
        },
    },
    "formatters": {
        "json": {
            "()": "apps.core.logging.StructuredJSONFormatter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_context", "sensitive_redaction"],
            "formatter": "json",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
    },
}

# Startup Validation Mode (Strict in staging/production, configurable locally)
LABOPS_STRICT_ENV_VALIDATION = False
LABOPS_VERIFY_DB_ROLE_ON_STARTUP = get_env_bool(
    "LABOPS_VERIFY_DB_ROLE_ON_STARTUP", default=False
)
