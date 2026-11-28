"""Celery configuration enforcing JSON serialization and queue isolation."""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

app = Celery("labops")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
