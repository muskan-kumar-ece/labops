"""Production environment settings with strict fail-fast security guards."""

from .base import *  # noqa: F403

LABOPS_ENVIRONMENT = "production"
DEBUG = False
COOKIE_SECURE = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
LABOPS_STRICT_ENV_VALIDATION = True
LABOPS_VERIFY_DB_ROLE_ON_STARTUP = True
SPECTACULAR_SETTINGS = {  # noqa: F405
    **SPECTACULAR_SETTINGS,  # noqa: F405
    "SERVE_PERMISSIONS": ["apps.permissions.evaluator.PlatformAdminMFARequired"],
}
