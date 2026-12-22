"""Base Django settings for the LabOps modular monolith."""

from __future__ import annotations

import os
from pathlib import Path

from config.settings._env import (
    build_databases_config,
    build_redis_cache_config,
    build_redis_tls_kwargs,
    load_project_dotenv,
)
from config.settings._env import (
    configure_shared_test_databases as configure_shared_test_databases,
)
from config.settings._env import (
    get_env_bool as get_env_bool,
)
from config.settings._env import (
    get_env_int as get_env_int,
)
from config.settings._env import (
    get_env_list as get_env_list,
)

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_project_dotenv(BASE_DIR)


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
    "apps.organizations.auth.VerifiedSessionTenantMiddleware",
    "apps.core.middleware.TenantContextMiddleware",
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

# PostgreSQL 16 Role & Endpoint Separation (ENVIRONMENT_CONFIGURATION.md §1.3, ADR-005)
# Supports Neon pooled (DATABASE_URL) vs direct migration (DATABASE_URL_UNPOOLED)
# and discrete DATABASE_* creds. SQLite is strictly prohibited everywhere.
DATABASES, _IS_MIGRATION_JOB = build_databases_config()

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
AUTH_USER_MODEL = "accounts.User"
# auth.E003: case-insensitive uq_users_email_lower enforces uniqueness at PG level.
# models.E034: PostgreSQL 16 permits 63-byte identifiers for DD §2.6-2.7 index names.
SILENCED_SYSTEM_CHECKS = ["auth.E003", "models.E034"]

# Cookies, Auth & Security Configurable Defaults (GOV-016/017/019 Pending Review)
COOKIE_SECURE = get_env_bool("COOKIE_SECURE", default=True)
COOKIE_SAMESITE = (os.environ.get("COOKIE_SAMESITE", "Lax") or "Lax").strip() or "Lax"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = COOKIE_SECURE
SESSION_COOKIE_SAMESITE = COOKIE_SAMESITE
CSRF_COOKIE_SECURE = COOKIE_SECURE
CSRF_COOKIE_SAMESITE = COOKIE_SAMESITE
CSRF_HEADER_NAME = "HTTP_X_CSRFTOKEN"
FRONTEND_ORIGIN = (
    os.environ.get("FRONTEND_ORIGIN", "http://localhost:3000").strip()
    or "http://localhost:3000"
)
LABOPS_PUBLIC_APP_URL = (
    os.environ.get("LABOPS_PUBLIC_APP_URL", "").strip()
    or os.environ.get("PUBLIC_APP_URL", "").strip()
)
TRUSTED_PROXY_IPS: tuple[str, ...] = tuple(
    hop.strip()
    for hop in os.environ.get("TRUSTED_PROXY_IPS", "").split(",")
    if hop.strip()
)

JWT_SIGNING_ALGORITHM = os.environ.get("JWT_SIGNING_ALGORITHM", "HS256")
JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY", "")
AUTH_ACCESS_TOKEN_TTL_MINUTES = get_env_int("AUTH_ACCESS_TOKEN_TTL_MINUTES", 15)
AUTH_REFRESH_TOKEN_TTL_DAYS = get_env_int("AUTH_REFRESH_TOKEN_TTL_DAYS", 7)
AUTH_PASSWORD_RESET_TTL_SECONDS = get_env_int("AUTH_PASSWORD_RESET_TTL_SECONDS", 1800)
AUTH_INVITATION_EXPIRY_HOURS = get_env_int("AUTH_INVITATION_EXPIRY_HOURS", 72)
# Configurable GOV-018 rate-limit thresholds (Pending Security Owner sign-off)
AUTH_LOGIN_RATE_LIMIT_MAX = get_env_int("AUTH_LOGIN_RATE_LIMIT_MAX", 5)
AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS = get_env_int(
    "AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300
)
AUTH_MFA_RATE_LIMIT_MAX = get_env_int("AUTH_MFA_RATE_LIMIT_MAX", 5)
AUTH_MFA_RATE_LIMIT_WINDOW_SECONDS = get_env_int(
    "AUTH_MFA_RATE_LIMIT_WINDOW_SECONDS", 300
)
AUTH_PASSWORD_RESET_RATE_LIMIT_MAX = get_env_int(
    "AUTH_PASSWORD_RESET_RATE_LIMIT_MAX", 3
)
AUTH_PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS = get_env_int(
    "AUTH_PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS", 900
)
# GOV-015 proposed permissions toggle (False until Security Owner approval)
LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS = get_env_bool(
    "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", default=False
)
# GOV-013 daily open-hours parameter (PENDING ratification; centralized policy)
LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY = get_env_int(
    "LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY", 8
)
# M4.4 calibration reminder day thresholds prior to next_due_date
CALIBRATION_DUE_ALERT_WINDOWS: tuple[int, ...] = (30, 7)
# M5.4 ResearchOps milestone approaching deadline notice window (days prior to due_date)
RESEARCHOPS_MILESTONE_APPROACHING_DAYS = get_env_int(
    "RESEARCHOPS_MILESTONE_APPROACHING_DAYS", 7
)
# M5.5 ResearchOps funding ledger budget/cash policies (RESEARCHOPS_SPECIFICATION §4.6)
RESEARCHOPS_FUNDING_STRICT_BUDGET = get_env_bool(
    "RESEARCHOPS_FUNDING_STRICT_BUDGET", default=True
)
RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND = get_env_bool(
    "RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND", default=False
)
MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY", "")
DEFAULT_GRACE_PERIOD_DAYS = get_env_int("DEFAULT_GRACE_PERIOD_DAYS", 15)

# Redis, Django Cache & Celery (Supports Upstash rediss:// TLS + DB /0 prefixing,
# and separate /0 vs /1 logical DBs on standard/local Redis per ENV_CONFIG §1.4)
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0").strip()
CELERY_BROKER_URL = os.environ.get(
    "CELERY_BROKER_URL", "redis://localhost:6379/1"
).strip()
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "").strip() or None
REDIS_SOCKET_CONNECT_TIMEOUT = get_env_int("REDIS_SOCKET_CONNECT_TIMEOUT", 5)
REDIS_SOCKET_TIMEOUT = get_env_int("REDIS_SOCKET_TIMEOUT", 5)
REDIS_SSL_CHECK_HOSTNAME = get_env_bool("REDIS_SSL_CHECK_HOSTNAME", default=True)
REDIS_CACHE_KEY_PREFIX = (
    os.environ.get("REDIS_CACHE_KEY_PREFIX", "labops:v1:cache").strip()
    or "labops:v1:cache"
)
CELERY_BROKER_KEY_PREFIX = (
    os.environ.get("CELERY_BROKER_KEY_PREFIX", "labops:v1:celery:").strip()
    or "labops:v1:celery:"
)

CACHES = build_redis_cache_config(
    REDIS_URL,
    key_prefix=REDIS_CACHE_KEY_PREFIX,
    socket_connect_timeout=REDIS_SOCKET_CONNECT_TIMEOUT,
    socket_timeout=REDIS_SOCKET_TIMEOUT,
    check_hostname=REDIS_SSL_CHECK_HOSTNAME,
)

if CELERY_BROKER_URL.lower().startswith("rediss://"):
    CELERY_BROKER_USE_SSL = build_redis_tls_kwargs(
        check_hostname=REDIS_SSL_CHECK_HOSTNAME
    )
if isinstance(CELERY_RESULT_BACKEND, str) and CELERY_RESULT_BACKEND.lower().startswith(
    "rediss://"
):
    CELERY_REDIS_BACKEND_USE_SSL = build_redis_tls_kwargs(
        check_hostname=REDIS_SSL_CHECK_HOSTNAME
    )

CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "global_keyprefix": CELERY_BROKER_KEY_PREFIX,
    "visibility_timeout": get_env_int("CELERY_VISIBILITY_TIMEOUT", 3600),
    "socket_connect_timeout": REDIS_SOCKET_CONNECT_TIMEOUT,
    "socket_timeout": REDIS_SOCKET_TIMEOUT,
    "retry_on_timeout": True,
    "health_check_interval": get_env_int("CELERY_REDIS_HEALTH_CHECK_INTERVAL", 30),
}
if CELERY_RESULT_BACKEND:
    CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {
        "global_keyprefix": os.environ.get(
            "CELERY_RESULT_KEY_PREFIX", "labops:v1:celery_result:"
        ).strip()
        or "labops:v1:celery_result:",
        "socket_connect_timeout": REDIS_SOCKET_CONNECT_TIMEOUT,
        "socket_timeout": REDIS_SOCKET_TIMEOUT,
        "retry_on_timeout": True,
    }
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
CELERY_TASK_ROUTES = {
    "outbox.*": {"queue": "outbox"},
    "notifications.*": {"queue": "notifications"},
    "documents.cleanup_stale_pending_uploads": {"queue": "scheduled"},
    "documents.*": {"queue": "imports_exports"},
    "reports.cleanup_expired_exports": {"queue": "scheduled"},
    "reports.*": {"queue": "imports_exports"},
    "subscriptions.*": {"queue": "scheduled"},
    "billing.*": {"queue": "scheduled"},
    "labops.run_daily_calibration_alert_sweep": {"queue": "scheduled"},
    "labops.*": {"queue": "imports_exports"},
    "researchops.run_daily_milestone_deadline_sweep": {"queue": "scheduled"},
    "researchops.*": {"queue": "imports_exports"},
    "industryops.run_daily_mou_expiry_sweep": {"queue": "scheduled"},
    "industryops.run_daily_internship_deadline_sweep": {"queue": "scheduled"},
    "industryops.*": {"queue": "imports_exports"},
}
CELERY_BEAT_SCHEDULE = {
    "outbox-fallback-sweep": {
        "task": "outbox.sweep_outbox_events",
        "schedule": 10.0,
        "options": {"queue": "outbox"},
    },
    "documents-stale-upload-cleanup": {
        "task": "documents.cleanup_stale_pending_uploads",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "subscriptions-daily-sweep": {
        "task": "subscriptions.run_daily_subscription_sweep",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "reports-expired-export-cleanup": {
        "task": "reports.cleanup_expired_exports",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "billing-expired-idempotency-cleanup": {
        "task": "billing.cleanup_expired_idempotency_records",
        "schedule": 3600.0,
        "options": {"queue": "scheduled"},
    },
    "labops-daily-calibration-alerts": {
        "task": "labops.run_daily_calibration_alert_sweep",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "researchops-daily-milestone-deadlines": {
        "task": "researchops.run_daily_milestone_deadline_sweep",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "industryops-daily-mou-expiry": {
        "task": "industryops.run_daily_mou_expiry_sweep",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
    "industryops-daily-internship-deadlines": {
        "task": "industryops.run_daily_internship_deadline_sweep",
        "schedule": 86400.0,
        "options": {"queue": "scheduled"},
    },
}

# Private S3-Compatible Storage (Cloudflare R2 / AWS S3 / local MinIO) & AV Flags
_RAW_S3_REGION = (os.environ.get("S3_REGION") or "").strip()
_S3_REGION_EXPLICIT = bool(_RAW_S3_REGION)
S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "").strip()
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "").strip()
S3_REGION = (
    _RAW_S3_REGION
    if _S3_REGION_EXPLICIT
    else (
        "auto"
        if "r2.cloudflarestorage.com" in S3_ENDPOINT_URL.lower()
        else "ap-south-1"
    )
)
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "").strip()
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "").strip()
S3_ADDRESSING_STYLE = os.environ.get("S3_ADDRESSING_STYLE", "").strip()
S3_SIGNATURE_VERSION = "s3v4"
CLAMAV_HOST = os.environ.get("CLAMAV_HOST", "")
MALWARE_SCAN_ENABLED = get_env_bool("MALWARE_SCAN_ENABLED", default=False)

# Transactional Email (provider-neutral SMTP abstraction; ENV_CONFIG §1.4)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = get_env_int("EMAIL_PORT", 1025)
EMAIL_HOST_USER = os.environ.get("EMAIL_USER", os.environ.get("EMAIL_HOST_USER", ""))
EMAIL_HOST_PASSWORD = os.environ.get(
    "EMAIL_PASSWORD", os.environ.get("EMAIL_HOST_PASSWORD", "")
)
EMAIL_USE_TLS = get_env_bool("EMAIL_USE_TLS", default=False)
EMAIL_USE_SSL = get_env_bool("EMAIL_USE_SSL", default=False)
DEFAULT_FROM_EMAIL = os.environ.get("FROM_EMAIL", "noreply@localhost")

DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB

# Security Headers
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# Django REST Framework (Default-Deny + Standard Error Envelope + OpenAPI v1)
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.organizations.auth.LabOpsCookieJWTAuthentication",
    ],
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
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAuthenticated"],
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "OrgUnitStatusEnum": "apps.organizations.models.OrgUnitStatus.choices",
        "TenantStatusEnum": "apps.organizations.models.TenantStatus.choices",
        "InvitationStatusEnum": "apps.organizations.models.InvitationStatus.choices",
        "MembershipStatusEnum": "apps.organizations.models.MembershipStatus.choices",
        "InstitutionRelationshipStatusEnum": (
            "apps.organizations.models.InstitutionRelationshipStatus.choices"
        ),
        "ScopeLevelEnum": "apps.organizations.models.ScopeLevel.choices",
        "SubscriptionStatusEnum": (
            "apps.subscriptions.models.SubscriptionStatus.choices"
        ),
        "RenewalStatusEnum": "apps.subscriptions.models.RenewalStatus.choices",
        "BillingIntervalEnum": "apps.subscriptions.models.BillingInterval.choices",
        "InvoiceStatusEnum": "apps.billing.models.InvoiceStatus.choices",
        "PaymentMethodEnum": "apps.billing.models.PaymentMethod.choices",
        "PaymentVerificationStatusEnum": (
            "apps.billing.models.PaymentVerificationStatus.choices"
        ),
        "SupportTicketStatusEnum": "apps.billing.models.SupportTicketStatus.choices",
        "SupportTicketPriorityEnum": (
            "apps.billing.models.SupportTicketPriority.choices"
        ),
        "FileUploadStatusEnum": "apps.documents.models.FileUploadStatus.choices",
        "FileScanStatusEnum": "apps.documents.models.FileScanStatus.choices",
        "DocumentModuleEnum": "apps.documents.models.DocumentModule.choices",
        "NotificationChannelEnum": (
            "apps.notifications.models.NotificationChannel.choices"
        ),
        "NotificationCategoryEnum": (
            "apps.notifications.models.NotificationCategory.choices"
        ),
        "NotificationDeliveryStatusEnum": (
            "apps.notifications.models.NotificationDeliveryStatus.choices"
        ),
        "ExportTypeEnum": "apps.reports.models.ExportType.choices",
        "ExportFormatEnum": "apps.reports.models.ExportFormat.choices",
        "ExportJobStatusEnum": "apps.reports.models.ExportJobStatus.choices",
        "LaboratoryStatusEnum": "apps.labops.enums.LaboratoryStatus.choices",
        "AssetConditionEnum": "apps.labops.enums.AssetCondition.choices",
        "AssetOperationalStatusEnum": (
            "apps.labops.enums.AssetOperationalStatus.choices"
        ),
        "AssetBookingModeEnum": "apps.labops.enums.AssetBookingMode.choices",
        "AssetDocumentTypeEnum": "apps.labops.enums.AssetDocumentType.choices",
        "MaintenancePriorityEnum": "apps.labops.enums.MaintenancePriority.choices",
        "MaintenanceTicketStatusEnum": (
            "apps.labops.enums.MaintenanceTicketStatus.choices"
        ),
        "CalibrationResultEnum": "apps.labops.enums.CalibrationResult.choices",
        "BookingResourceTypeEnum": "apps.labops.enums.BookingResourceType.choices",
        "BookingStatusEnum": "apps.labops.enums.BookingStatus.choices",
        "BookingApprovalDecisionEnum": (
            "apps.labops.enums.BookingApprovalDecision.choices"
        ),
        "ImportJobStatusEnum": "apps.labops.enums.ImportJobStatus.choices",
        "ProjectMemberRoleEnum": ("apps.researchops.enums.ProjectMemberRole.choices"),
        "GuideRoleEnum": "apps.researchops.enums.GuideRole.choices",
        "ProjectDocumentTypeEnum": (
            "apps.researchops.enums.ProjectDocumentType.choices"
        ),
        "ResearchMilestoneStatusEnum": (
            "apps.researchops.enums.ResearchMilestoneStatus.choices"
        ),
        "FundingSourceTypeEnum": ("apps.researchops.enums.FundingSourceType.choices"),
        "ResearchFundingStatusEnum": (
            "apps.researchops.enums.ResearchFundingStatus.choices"
        ),
        "FundingTransactionTypeEnum": (
            "apps.researchops.enums.FundingTransactionType.choices"
        ),
        "PublicationTypeEnum": "apps.researchops.enums.PublicationType.choices",
        "VerificationStatusEnum": ("apps.researchops.enums.VerificationStatus.choices"),
        "VerificationDecisionEnum": (
            "apps.researchops.enums.VerificationDecision.choices"
        ),
        "PatentStatusEnum": "apps.researchops.enums.PatentStatus.choices",
        "IncubationStageEnum": "apps.researchops.enums.IncubationStage.choices",
        "PrototypeStatusEnum": "apps.researchops.enums.PrototypeStatus.choices",
        "StudentProfileStatusEnum": (
            "apps.researchops.enums.StudentProfileStatus.choices"
        ),
        "ResearchProjectTypeEnum": (
            "apps.researchops.enums.ResearchProjectType.choices"
        ),
        "ResearchProjectStatusEnum": (
            "apps.researchops.enums.ResearchProjectStatus.choices"
        ),
        "CompanyStatusEnum": "apps.industryops.enums.CompanyStatus.choices",
        "InteractionTypeEnum": "apps.industryops.enums.InteractionType.choices",
        "MouStatusEnum": "apps.industryops.enums.MouStatus.choices",
        "MouRenewalStatusEnum": "apps.industryops.enums.MouRenewalStatus.choices",
        "InternshipSourceChannelEnum": (
            "apps.industryops.enums.InternshipSourceChannel.choices"
        ),
        "InternshipOpportunityStatusEnum": (
            "apps.industryops.enums.InternshipOpportunityStatus.choices"
        ),
        "InternshipApplicationStatusEnum": (
            "apps.industryops.enums.InternshipApplicationStatus.choices"
        ),
        "StudentInternshipStatusEnum": (
            "apps.industryops.enums.StudentInternshipStatus.choices"
        ),
        "IndustryVisitStatusEnum": (
            "apps.industryops.enums.IndustryVisitStatus.choices"
        ),
        "ExpertSessionStatusEnum": (
            "apps.industryops.enums.ExpertSessionStatus.choices"
        ),
        "SponsoredProjectStatusEnum": (
            "apps.industryops.enums.SponsoredProjectStatus.choices"
        ),
    },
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
