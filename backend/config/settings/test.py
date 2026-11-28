"""Test settings for automated pytest runs against real PostgreSQL 16."""

from __future__ import annotations

import base64
import os
import secrets

from .base import *  # noqa: F403

LABOPS_ENVIRONMENT = "test"
DEBUG = False
COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(48)
JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY") or secrets.token_urlsafe(48)
MFA_ENCRYPTION_KEY = os.environ.get("MFA_ENCRYPTION_KEY") or (
    base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
)

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
LABOPS_STRICT_ENV_VALIDATION = False
LABOPS_VERIFY_DB_ROLE_ON_STARTUP = False
