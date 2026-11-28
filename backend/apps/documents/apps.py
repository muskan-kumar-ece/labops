"""Django AppConfig for documents."""

from django.apps import AppConfig


class DocumentsConfig(AppConfig):
    """Phase-0 module boundary configuration for documents."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.documents"
    verbose_name = "Private S3 Documents and Presigning"
