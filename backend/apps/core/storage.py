"""Provider-neutral S3 / Cloudflare R2 object storage configuration interface.

Prepares Phase-3 private document workflows without hardcoding credentials or
prematurely implementing FileRecord endpoints. Cloudflare R2 and local MinIO
remain strictly optional in Phase-0/1 development unless explicitly checked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client
else:
    S3Client = Any


@dataclass(frozen=True, slots=True)
class ObjectStorageConfig:
    """Resolved S3-compatible configuration for AWS S3, Cloudflare R2, or MinIO."""

    bucket_name: str
    region: str
    endpoint_url: str
    access_key_id: str
    secret_access_key: str
    signature_version: str = "s3v4"
    addressing_style: str = "auto"

    @property
    def is_cloudflare_r2(self) -> bool:
        """Return True when endpoint targets Cloudflare R2 storage API."""
        return "r2.cloudflarestorage.com" in self.endpoint_url.lower()

    @property
    def provider_name(self) -> str:
        """Return canonical sanitized provider label for logs/diagnostics."""
        ep = self.endpoint_url.lower()
        if self.is_cloudflare_r2:
            return "cloudflare_r2"
        if "localhost" in ep or "127.0.0.1" in ep or "minio" in ep:
            return "minio_local"
        if ep:
            return "s3_compatible"
        return "aws_s3"

    @property
    def is_configured(self) -> bool:
        """Return True when bucket and credentials are populated cleanly."""
        return bool(
            self.bucket_name.strip()
            and self.access_key_id.strip()
            and self.secret_access_key.strip()
        )

    def missing_fields(self) -> list[str]:
        """List required setting names absent for live S3/R2 operations."""
        missing: list[str] = []
        if not self.bucket_name.strip():
            missing.append("S3_BUCKET_NAME")
        if not self.access_key_id.strip():
            missing.append("S3_ACCESS_KEY_ID")
        if not self.secret_access_key.strip():
            missing.append("S3_SECRET_ACCESS_KEY")
        return missing

    def redacted_summary(self) -> dict[str, str]:
        """Return non-secret storage configuration metadata."""
        return {
            "provider": self.provider_name,
            "bucket": self.bucket_name or "<unset>",
            "region": self.region or "<unset>",
            "endpoint": self.endpoint_url or "<aws-default>",
            "configured": "yes" if self.is_configured else "no",
        }


def get_object_storage_config() -> ObjectStorageConfig:
    """Resolve current S3/R2 storage configuration from Django settings."""
    bucket = str(getattr(settings, "S3_BUCKET_NAME", "") or "").strip()
    endpoint = str(getattr(settings, "S3_ENDPOINT_URL", "") or "").strip()
    raw_region = str(getattr(settings, "S3_REGION", "") or "").strip()
    is_r2 = "r2.cloudflarestorage.com" in endpoint.lower()
    # Cloudflare R2 requires region='auto' unless caller explicitly pins one.
    region = raw_region or ("auto" if is_r2 else "ap-south-1")
    if (
        is_r2
        and raw_region in {"", "ap-south-1"}
        and not getattr(settings, "_S3_REGION_EXPLICIT", False)
    ):
        region = "auto"

    raw_style = str(getattr(settings, "S3_ADDRESSING_STYLE", "") or "").strip()
    if not raw_style:
        if "localhost" in endpoint.lower() or "127.0.0.1" in endpoint.lower():
            raw_style = "path"
        elif is_r2:
            raw_style = "virtual"
        else:
            raw_style = "auto"

    return ObjectStorageConfig(
        bucket_name=bucket,
        region=region,
        endpoint_url=endpoint,
        access_key_id=str(getattr(settings, "S3_ACCESS_KEY_ID", "") or "").strip(),
        secret_access_key=str(
            getattr(settings, "S3_SECRET_ACCESS_KEY", "") or ""
        ).strip(),
        signature_version=str(
            getattr(settings, "S3_SIGNATURE_VERSION", "s3v4") or "s3v4"
        ),
        addressing_style=raw_style,
    )


def create_s3_client(config: ObjectStorageConfig | None = None) -> S3Client:
    """Construct boto3 S3 client configured cleanly for Cloudflare R2, S3, or MinIO."""
    resolved = config or get_object_storage_config()
    missing = resolved.missing_fields()
    if missing:
        raise ImproperlyConfigured(
            "Object storage is not configured; missing environment variables: "
            + ", ".join(missing)
        )
    if resolved.is_cloudflare_r2 and resolved.region.lower() != "auto":
        raise ImproperlyConfigured(
            "Cloudflare R2 requires S3_REGION='auto' for S3v4 presigned requests."
        )
    if resolved.is_cloudflare_r2 and not resolved.endpoint_url.lower().startswith(
        "https://"
    ):
        raise ImproperlyConfigured(
            "Cloudflare R2 S3_ENDPOINT_URL must use HTTPS (https://<account>.r2.cloudflarestorage.com)."
        )

    botocore_cfg = Config(
        signature_version=resolved.signature_version,
        s3={"addressing_style": resolved.addressing_style},
        retries={"max_attempts": 2, "mode": "standard"},
    )
    client_kwargs: dict[str, Any] = {
        "aws_access_key_id": resolved.access_key_id,
        "aws_secret_access_key": resolved.secret_access_key,
        "region_name": resolved.region,
        "config": botocore_cfg,
    }
    if resolved.endpoint_url:
        client_kwargs["endpoint_url"] = resolved.endpoint_url
    return boto3.client("s3", **client_kwargs)


def verify_bucket_access(config: ObjectStorageConfig | None = None) -> dict[str, str]:
    """Run non-destructive head_bucket check verifying S3/R2 connectivity."""
    resolved = config or get_object_storage_config()
    client = create_s3_client(resolved)
    client.head_bucket(Bucket=resolved.bucket_name)
    return resolved.redacted_summary()
