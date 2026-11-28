"""Local development settings for LabOps."""

from __future__ import annotations

import base64
import os
import secrets

from .base import *  # noqa: F403
from .base import CSRF_TRUSTED_ORIGINS as _BASE_CSRF_TRUSTED_ORIGINS

LABOPS_ENVIRONMENT = "local"
DEBUG = True
COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(48)
JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY") or secrets.token_urlsafe(48)
MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY") or (
    base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
)

CSRF_TRUSTED_ORIGINS = _BASE_CSRF_TRUSTED_ORIGINS or [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
LABOPS_STRICT_ENV_VALIDATION = False
