"""Filename sanitization, extension/MIME allowlists & magic-byte validation."""

from __future__ import annotations

import hashlib
import posixpath
import re
import uuid
from dataclasses import dataclass
from typing import Any, BinaryIO

from apps.core.exceptions import (
    FileTooLargeError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid

_MB = 1024 * 1024

BLOCKED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".svg",
        ".svgz",
        ".exe",
        ".dll",
        ".bat",
        ".cmd",
        ".sh",
        ".msi",
        ".html",
        ".htm",
        ".xhtml",
        ".js",
        ".mjs",
        ".cjs",
        ".php",
        ".jsp",
        ".asp",
        ".aspx",
        ".py",
        ".pl",
        ".rb",
        ".ps1",
        ".vbs",
    }
)


@dataclass(frozen=True, slots=True)
class AllowedFilePolicy:
    """Permitted extension rules matching SECURITY_SPECIFICATION.md §16."""

    extension: str
    allowed_mimes: frozenset[str]
    max_bytes: int


ALLOWED_FILE_POLICIES: dict[str, AllowedFilePolicy] = {
    ".pdf": AllowedFilePolicy(
        extension=".pdf",
        allowed_mimes=frozenset({"application/pdf"}),
        max_bytes=25 * _MB,
    ),
    ".docx": AllowedFilePolicy(
        extension=".docx",
        allowed_mimes=frozenset(
            {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        ),
        max_bytes=25 * _MB,
    ),
    ".xlsx": AllowedFilePolicy(
        extension=".xlsx",
        allowed_mimes=frozenset(
            {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
        ),
        max_bytes=20 * _MB,
    ),
    ".csv": AllowedFilePolicy(
        extension=".csv",
        allowed_mimes=frozenset({"text/csv", "application/csv", "text/plain"}),
        max_bytes=20 * _MB,
    ),
    ".zip": AllowedFilePolicy(
        extension=".zip",
        allowed_mimes=frozenset({"application/zip", "application/x-zip-compressed"}),
        max_bytes=50 * _MB,
    ),
    ".png": AllowedFilePolicy(
        extension=".png",
        allowed_mimes=frozenset({"image/png"}),
        max_bytes=10 * _MB,
    ),
    ".jpg": AllowedFilePolicy(
        extension=".jpg",
        allowed_mimes=frozenset({"image/jpeg"}),
        max_bytes=10 * _MB,
    ),
    ".jpeg": AllowedFilePolicy(
        extension=".jpeg",
        allowed_mimes=frozenset({"image/jpeg"}),
        max_bytes=10 * _MB,
    ),
    ".webp": AllowedFilePolicy(
        extension=".webp",
        allowed_mimes=frozenset({"image/webp"}),
        max_bytes=10 * _MB,
    ),
}

# Upload endpoints only allow document/image files; .zip is system-export only.
USER_UPLOAD_EXTENSIONS: frozenset[str] = frozenset(
    ALLOWED_FILE_POLICIES.keys() - {".zip"}
)

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
SAFE_RESOURCE_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_SAFE_RESOURCE_RE = SAFE_RESOURCE_TYPE_RE

_EXECUTABLE_OR_SCRIPT_SIGNATURES: tuple[bytes, ...] = (
    b"MZ",  # PE / Windows .exe / .dll
    b"\x7fELF",  # Linux ELF binary
    b"\xca\xfe\xba\xbe",  # Mach-O / Java class
    b"\xfe\xed\xfa",  # Mach-O
    b"#!",  # Shebang script
    b"<?php",
)


def sanitize_filename(raw_name: str) -> tuple[str, str]:
    """Return `(safe_filename, lowercase_extension)` stripping path traversal."""
    cleaned = (raw_name or "").replace("\x00", "").replace("\\", "/").strip()
    basename = posixpath.basename(cleaned)
    if not basename or basename in {".", ".."}:
        raise ValidationDomainError("Filename must not be blank or a path reference.")

    if "." not in basename:
        raise UnsupportedFileTypeError(
            "Files must carry a supported document or image extension."
        )

    stem_raw, ext_raw = basename.rsplit(".", 1)
    ext = f".{ext_raw.lower().strip()}"
    if ext in BLOCKED_EXTENSIONS:
        raise UnsupportedFileTypeError(
            f"File extension '{ext}' is blocked for security reasons."
        )

    safe_stem = _SAFE_STEM_RE.sub("_", stem_raw).strip("._-") or "document"
    safe_stem = safe_stem[:120]
    safe_name = f"{safe_stem}{ext}"
    return safe_name, ext


def normalize_resource_type(raw_resource: str) -> str:
    """Validate and normalize resource directory segment for safe S3 key paths."""
    cleaned = (raw_resource or "").strip().lower().replace(" ", "_")
    if not _SAFE_RESOURCE_RE.match(cleaned):
        raise ValidationDomainError(
            "resource_type must be 1-48 lowercase alphanumeric/underscore characters."
        )
    return cleaned


def coerce_domain_uuid(value: Any, *, field_label: str) -> uuid.UUID:
    """Validate UUID inputs and raise 400 ValidationDomainError when malformed."""
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValidationDomainError(f"{field_label} must be a valid UUID.")
    try:
        return coerce_uuid(value.strip())
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationDomainError(f"{field_label} must be a valid UUID.") from exc


def validate_upload_metadata(
    *,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    allow_zip: bool = False,
) -> tuple[str, str, AllowedFilePolicy]:
    """Validate extension allowlist, MIME match, and size limit prior to presigning."""
    safe_name, ext = sanitize_filename(original_filename)
    allowed_exts = ALLOWED_FILE_POLICIES.keys() if allow_zip else USER_UPLOAD_EXTENSIONS
    if ext not in allowed_exts:
        raise UnsupportedFileTypeError(
            f"File extension '{ext}' is not supported for this operation."
        )

    policy = ALLOWED_FILE_POLICIES[ext]
    normalized_mime = (mime_type or "").split(";")[0].strip().lower()
    if normalized_mime not in policy.allowed_mimes:
        raise UnsupportedFileTypeError(
            f"MIME type '{normalized_mime}' is not valid for '{ext}' uploads."
        )

    if size_bytes <= 0:
        raise ValidationDomainError("Uploaded file size_bytes must be positive.")
    if size_bytes > policy.max_bytes:
        limit_mb = policy.max_bytes // _MB
        raise FileTooLargeError(
            f"File '{safe_name}' exceeds maximum size of {limit_mb} MB for '{ext}'."
        )
    return safe_name, normalized_mime, policy


def _contains_active_markup(head_lower: bytes) -> bool:
    stripped = head_lower.lstrip()
    return (
        stripped.startswith(b"<svg")
        or stripped.startswith(b"<!doctype html")
        or stripped.startswith(b"<html")
        or stripped.startswith(b"<script")
        or b"<svg" in head_lower[:512]
        or b"<script" in head_lower[:512]
    )


def verify_magic_bytes(extension: str, header_bytes: bytes) -> tuple[bool, str]:
    """Inspect magic bytes ensuring content matches the declared file extension."""
    if not header_bytes:
        return False, "Empty file body rejected."

    for sig in _EXECUTABLE_OR_SCRIPT_SIGNATURES:
        if header_bytes.startswith(sig):
            return False, "Executable or script header detected inside upload."

    ext = extension.lower()
    if ext == ".pdf":
        if header_bytes.lstrip().startswith(b"%PDF-"):
            return True, "ok"
        return False, "File bytes do not start with valid %PDF- signature."

    if ext == ".png":
        if header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return True, "ok"
        return False, "File bytes do not match PNG signature."

    if ext in {".jpg", ".jpeg"}:
        if header_bytes.startswith(b"\xff\xd8\xff"):
            return True, "ok"
        return False, "File bytes do not match JPEG signature."

    if ext == ".webp":
        if (
            len(header_bytes) >= 12
            and header_bytes[:4] == b"RIFF"
            and header_bytes[8:12] == b"WEBP"
        ):
            return True, "ok"
        return False, "File bytes do not match WebP RIFF/WEBP signature."

    if ext in {".docx", ".xlsx", ".zip"}:
        if header_bytes.startswith(b"PK\x03\x04") or header_bytes.startswith(
            b"PK\x05\x06"
        ):
            return True, "ok"
        return False, "Archive / OOXML file does not start with valid ZIP PK header."

    if ext == ".csv":
        if b"\x00" in header_bytes:
            return False, "Binary NUL bytes rejected in CSV upload."
        if header_bytes.startswith(
            (b"%PDF-", b"\x89PNG", b"\xff\xd8\xff", b"PK\x03\x04")
        ):
            return False, "Binary document header rejected inside CSV upload."
        lowered = header_bytes.lower()
        if _contains_active_markup(lowered):
            return False, "HTML or SVG markup rejected inside CSV upload."
        try:
            header_bytes.decode("utf-8")
        except UnicodeDecodeError:
            try:
                header_bytes.decode("latin-1")
            except UnicodeDecodeError:
                return False, "CSV bytes are not valid readable text."
        return True, "ok"

    return False, f"Unsupported extension '{ext}'."


def inspect_stream_and_checksum(
    stream: BinaryIO, *, extension: str, max_bytes: int
) -> tuple[bool, str, int, str]:
    """Stream object bytes in 64KB chunks, returning `(valid, msg, size, sha256)`."""
    digest = hashlib.sha256()
    head = bytearray()
    total_size = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        if len(head) < 4096:
            head.extend(chunk[: 4096 - len(head)])
        total_size += len(chunk)
        if total_size > max_bytes:
            raise FileTooLargeError(
                "Actual uploaded object exceeds allowed file limit."
            )
        digest.update(chunk)

    valid, msg = verify_magic_bytes(extension, bytes(head))
    return valid, msg, total_size, digest.hexdigest()
