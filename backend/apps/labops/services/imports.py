"""Extensible bulk institutional data import framework (M4.6 ASSETS pipeline)."""

from __future__ import annotations

import csv
import io
import logging
import posixpath
import uuid
import zipfile
import zlib
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

import openpyxl
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.audit.services import AuditService
from apps.core.csv_safety import render_csv_bytes
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    assert_entitlement_quota,
    get_commercial_quota_provider,
    quota_fail_closed_scope,
)
from apps.core.storage import get_object_storage_config
from apps.core.tenancy import active_tenant_id, tenant_context
from apps.documents.models import DocumentModule, FileRecord
from apps.documents.services import read_available_file_bytes, store_generated_file
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetBookingMode,
    AssetCondition,
    AssetOperationalStatus,
    ImportJobStatus,
    LaboratoryStatus,
)
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import (
    Asset,
    AssetCategory,
    AssetStatusHistory,
    ImportJob,
    Laboratory,
    Supplier,
)
from apps.labops.quota_guards import (
    ASSET_QUOTA_KEY,
    assert_labops_quota,
    count_non_retired_assets,
)
from apps.labops.selectors import import_job_allowed_in_scope
from apps.labops.services.assets import generate_opaque_qr_identifier
from apps.labops.services.documents import (
    ASSET_IMPORT_ALLOWED_EXTENSIONS,
    validate_labops_file_for_linking,
)
from apps.labops.services.maintenance import resolve_scoped_lab_recipients
from apps.organizations.models import Campus, ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from celery import current_app as celery_app

logger = logging.getLogger("labops.imports")

MAX_IMPORT_FILE_BYTES = 20 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_MEMBER_COUNT = 256
MAX_XLSX_COMPRESSION_RATIO = 100
MAX_PREVIEW_SAMPLE_ROWS = 20
MAX_STORED_ERRORS = 100

IMPORT_TYPE_ASSETS = "ASSETS"

ASSET_REQUIRED_COLUMNS: tuple[str, ...] = (
    "asset_code",
    "name",
    "laboratory_code",
    "category_code",
)
ASSET_OPTIONAL_COLUMNS: tuple[str, ...] = (
    "campus_code",
    "supplier_id",
    "supplier_name",
    "manufacturer",
    "model_number",
    "serial_number",
    "purchase_date",
    "purchase_cost_paise",
    "warranty_expiry",
    "condition",
    "operational_status",
    "is_bookable",
    "booking_mode",
    "specifications",
)
ASSET_ALL_COLUMNS: tuple[str, ...] = ASSET_REQUIRED_COLUMNS + ASSET_OPTIONAL_COLUMNS

_HEADER_ALIASES: dict[str, str] = {
    "asset_code": "asset_code",
    "code": "asset_code",
    "equipment_code": "asset_code",
    "asset_name": "name",
    "equipment_name": "name",
    "name": "name",
    "laboratory_code": "laboratory_code",
    "lab_code": "laboratory_code",
    "lab": "laboratory_code",
    "laboratory": "laboratory_code",
    "campus_code": "campus_code",
    "campus": "campus_code",
    "category_code": "category_code",
    "category": "category_code",
    "supplier_id": "supplier_id",
    "supplier_name": "supplier_name",
    "supplier": "supplier_name",
    "vendor": "supplier_name",
    "vendor_name": "supplier_name",
    "manufacturer": "manufacturer",
    "make": "manufacturer",
    "model_number": "model_number",
    "model": "model_number",
    "serial_number": "serial_number",
    "serial": "serial_number",
    "serial_no": "serial_number",
    "purchase_date": "purchase_date",
    "purchase_cost_paise": "purchase_cost_paise",
    "cost_paise": "purchase_cost_paise",
    "warranty_expiry": "warranty_expiry",
    "warranty_date": "warranty_expiry",
    "condition": "condition",
    "operational_status": "operational_status",
    "status": "operational_status",
    "is_bookable": "is_bookable",
    "bookable": "is_bookable",
    "booking_mode": "booking_mode",
    "specifications": "specifications",
    "specs": "specifications",
}


@dataclass(frozen=True, slots=True)
class ImporterSpec:
    """Registry definition for a supported LabOps bulk import entity pipeline."""

    import_type: str
    required_columns: tuple[str, ...]
    optional_columns: tuple[str, ...]
    validate_handler: Callable[..., ImportJob]
    execute_handler: Callable[..., ImportJob]


@dataclass(frozen=True, slots=True)
class ParsedSheetRow:
    """Single non-empty tabular row paired with its 1-based physical row index."""

    row_number: int
    values: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class ParsedTabularFile:
    """Normalized headers and rows extracted from CSV or XLSX input."""

    detected_headers: tuple[str, ...]
    rows: tuple[ParsedSheetRow, ...]
    file_format: str


@dataclass(frozen=True, slots=True)
class ValidatedAssetRow:
    """Fully resolved, scoped, type-safe asset record ready for atomic bulk insert."""

    row_number: int
    campus_id: uuid.UUID
    department_id: uuid.UUID
    laboratory_id: uuid.UUID
    laboratory_code: str
    category_id: uuid.UUID
    category_code: str
    supplier_id: uuid.UUID | None
    asset_code: str
    name: str
    manufacturer: str
    model_number: str
    serial_number: str
    purchase_date: date | None
    purchase_cost_paise: int | None
    warranty_expiry: date | None
    condition: str
    operational_status: str
    is_bookable: bool
    booking_mode: str
    specifications: str

    def to_sample_dict(self) -> dict[str, Any]:
        """Serialize compact preview row for ImportJob validation summary."""
        return {
            "row_number": self.row_number,
            "asset_code": self.asset_code,
            "name": self.name,
            "laboratory_code": self.laboratory_code,
            "category_code": self.category_code,
            "operational_status": self.operational_status,
            "condition": self.condition,
            "purchase_cost_paise": self.purchase_cost_paise,
        }


@dataclass(frozen=True, slots=True)
class ImportRowError:
    """Structured per-row validation error exported to error_summary & CSV."""

    row_number: int
    asset_code: str
    field: str
    error_code: str
    message: str
    raw_preview: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize bounded error detail into JSON-safe dict."""
        return {
            "row_number": self.row_number,
            "asset_code": self.asset_code,
            "field": self.field,
            "error_code": self.error_code,
            "message": self.message,
        }


_IMPORTER_REGISTRY: dict[str, ImporterSpec] = {}


def register_importer(spec: ImporterSpec) -> None:
    """Register an entity pipeline handler in the extensible bulk import registry."""
    _IMPORTER_REGISTRY[spec.import_type.strip().upper()] = spec


def get_importer_spec(import_type: str) -> ImporterSpec:
    """Resolve an import_type handler cleanly or raise ValidationDomainError."""
    clean_type = (import_type or "").strip().upper()
    spec = _IMPORTER_REGISTRY.get(clean_type)
    if spec is None:
        supported = ", ".join(sorted(_IMPORTER_REGISTRY.keys())) or "ASSETS"
        raise ValidationDomainError(
            f"Unsupported import_type '{import_type}'. Supported types: {supported}."
        )
    return spec


def _normalize_header_token(raw_header: Any) -> str:
    text = "" if raw_header is None else str(raw_header)
    clean = text.strip().lower().replace("-", "_").replace(" ", "_")
    while "__" in clean:
        clean = clean.replace("__", "_")
    return clean.strip("_")


def _cell_to_clean_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value)
    if "\x00" in text:
        raise ValidationDomainError(
            "Null bytes (\\x00) are not permitted in import data."
        )
    return text.strip()


def _parse_csv_bytes(raw_bytes: bytes) -> ParsedTabularFile:
    if b"\x00" in raw_bytes:
        raise ValidationDomainError("CSV file contains disallowed NUL bytes (\\x00).")
    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationDomainError("CSV file must be UTF-8 encoded text.") from exc

    reader = csv.reader(io.StringIO(decoded))
    header_row = next(reader, None)
    if header_row is None:
        raise ValidationDomainError("Uploaded CSV file is empty.")

    raw_headers = [str(cell).strip() for cell in header_row]
    if not any(raw_headers):
        raise ValidationDomainError("Header row cannot be blank.")
    if len(set(raw_headers)) != len(raw_headers) and any(
        raw_headers.count(h) > 1 for h in raw_headers if h
    ):
        raise ValidationDomainError("CSV header row contains duplicate column names.")

    data_rows: list[ParsedSheetRow] = []
    for row_idx, row in enumerate(reader, start=2):
        if not any(_cell_to_clean_str(cell) for cell in row):
            continue
        if len(data_rows) >= MAX_IMPORT_ROWS:
            raise ValidationDomainError(
                f"Bulk import files cannot exceed {MAX_IMPORT_ROWS} data rows."
            )
        data_rows.append(ParsedSheetRow(row_number=row_idx, values=tuple(row)))

    if not data_rows:
        raise ValidationDomainError("Uploaded CSV file contains no asset data rows.")
    return ParsedTabularFile(
        detected_headers=tuple(raw_headers),
        rows=tuple(data_rows),
        file_format="CSV",
    )


_XLSX_STREAM_CHUNK_BYTES = 65536


def _inspect_xlsx_zip_safety(raw_bytes: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r") as zf:
            infos = zf.infolist()
            if not infos:
                raise ValidationDomainError("Uploaded XLSX archive is empty.")
            if len(infos) > MAX_XLSX_MEMBER_COUNT:
                raise ValidationDomainError(
                    "XLSX archive exceeds maximum internal entry limit."
                )
            declared_total = 0
            declared_compressed_total = 0
            actual_total = 0
            archive_size = len(raw_bytes)
            for info in infos:
                parts = info.filename.replace("\\", "/").split("/")
                if info.filename.startswith(("/", "\\")) or ".." in parts:
                    raise ValidationDomainError(
                        "XLSX archive contains unsafe entry paths."
                    )
                if info.file_size < 0 or info.compress_size < 0:
                    raise ValidationDomainError(
                        "XLSX archive failed compression safety checks."
                    )
                if info.compress_size == 0 and info.file_size > 0:
                    raise ValidationDomainError(
                        "XLSX archive failed compression safety checks."
                    )
                declared_compressed_total += int(info.compress_size)
                if (
                    info.compress_size > archive_size
                    or declared_compressed_total > archive_size
                ):
                    raise ValidationDomainError(
                        "XLSX archive metadata does not match archive size."
                    )
                declared_total += int(info.file_size)
                if declared_total > MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise ValidationDomainError(
                        "XLSX workbook exceeds maximum safe uncompressed size."
                    )
                if info.compress_size > 0 and (
                    info.file_size / info.compress_size > MAX_XLSX_COMPRESSION_RATIO
                ):
                    raise ValidationDomainError(
                        "XLSX archive failed compression safety checks."
                    )

                is_xml_entry = info.filename.lower().endswith((".xml", ".rels"))
                xml_tail = b""
                actual_member_bytes = 0
                max_member_by_ratio = (
                    int(info.compress_size) * MAX_XLSX_COMPRESSION_RATIO
                    if info.compress_size > 0
                    else 0
                )
                with zf.open(info, mode="r") as member_stream:
                    while True:
                        chunk = member_stream.read(_XLSX_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        chunk_len = len(chunk)
                        actual_member_bytes += chunk_len
                        actual_total += chunk_len
                        if info.compress_size == 0 and actual_member_bytes > 0:
                            raise ValidationDomainError(
                                "XLSX archive failed compression safety checks."
                            )
                        if (
                            info.compress_size > 0
                            and actual_member_bytes > max_member_by_ratio
                        ):
                            raise ValidationDomainError(
                                "XLSX archive failed compression safety checks."
                            )
                        if actual_total > MAX_XLSX_UNCOMPRESSED_BYTES:
                            raise ValidationDomainError(
                                "XLSX workbook exceeds maximum safe uncompressed size."
                            )
                        if is_xml_entry:
                            normalized_xml = (
                                xml_tail + chunk.replace(b"\x00", b"").lower()
                            )
                            if (
                                b"<!doctype" in normalized_xml
                                or b"<!entity" in normalized_xml
                            ):
                                raise ValidationDomainError(
                                    "XLSX XML entries must not contain DOCTYPE or "
                                    "ENTITY declarations."
                                )
                            xml_tail = normalized_xml[-16:]
                if actual_member_bytes != int(info.file_size):
                    raise ValidationDomainError(
                        "XLSX archive metadata does not match decompressed entry size."
                    )
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValidationDomainError(
            "Uploaded .xlsx file is corrupt or not a valid OpenXML archive."
        ) from exc


def _parse_xlsx_bytes(raw_bytes: bytes) -> ParsedTabularFile:
    _inspect_xlsx_zip_safety(raw_bytes)
    wb = None
    try:
        wb = openpyxl.load_workbook(
            io.BytesIO(raw_bytes),
            read_only=True,
            data_only=True,
        )
        ws = wb.active
        if ws is None:
            raise ValidationDomainError(
                "XLSX workbook does not contain an active sheet."
            )

        row_iter = ws.iter_rows(values_only=True)
        try:
            header_tuple = next(row_iter)
        except StopIteration as exc:
            raise ValidationDomainError("Uploaded XLSX sheet is empty.") from exc

        raw_headers = [_cell_to_clean_str(cell) for cell in header_tuple]
        while raw_headers and not raw_headers[-1]:
            raw_headers.pop()
        if not any(raw_headers):
            raise ValidationDomainError("XLSX header row cannot be blank.")
        non_blank = [h for h in raw_headers if h]
        if len(set(non_blank)) != len(non_blank):
            raise ValidationDomainError(
                "XLSX header row contains duplicate column names."
            )

        data_rows: list[ParsedSheetRow] = []
        width = len(raw_headers)
        for row_idx, row in enumerate(row_iter, start=2):
            sliced = tuple(row[:width])
            if not any(_cell_to_clean_str(cell) for cell in sliced):
                continue
            if len(data_rows) >= MAX_IMPORT_ROWS:
                raise ValidationDomainError(
                    f"Bulk import files cannot exceed {MAX_IMPORT_ROWS} data rows."
                )
            data_rows.append(ParsedSheetRow(row_number=row_idx, values=sliced))

        if not data_rows:
            raise ValidationDomainError("Uploaded XLSX sheet contains no data rows.")
        return ParsedTabularFile(
            detected_headers=tuple(raw_headers),
            rows=tuple(data_rows),
            file_format="XLSX",
        )
    except ValidationDomainError:
        raise
    except Exception as exc:
        raise ValidationDomainError("Unable to parse uploaded Excel workbook.") from exc
    finally:
        if wb is not None:
            wb.close()


def _parse_tabular_payload(
    *, file_record: FileRecord, raw_bytes: bytes
) -> ParsedTabularFile:
    _, ext = posixpath.splitext((file_record.original_filename or "").strip().lower())
    if ext == ".csv":
        return _parse_csv_bytes(raw_bytes)
    if ext == ".xlsx":
        return _parse_xlsx_bytes(raw_bytes)
    raise ValidationDomainError(
        "Bulk imports support only CSV (.csv) and Excel (.xlsx) files."
    )


def _resolve_column_indices(
    *,
    detected_headers: tuple[str, ...],
    explicit_mapping: dict[str, str] | None,
) -> tuple[dict[str, str], dict[str, int]]:
    """Map canonical asset fields to header names & 0-based column indices."""
    header_to_index: dict[str, int] = {}
    normalized_to_header: dict[str, str] = {}
    for idx, hdr in enumerate(detected_headers):
        if hdr:
            header_to_index[hdr] = idx
            normalized_to_header.setdefault(_normalize_header_token(hdr), hdr)

    resolved_mapping: dict[str, str] = {}
    if explicit_mapping:
        if not isinstance(explicit_mapping, dict):
            raise ValidationDomainError("column_mapping must be a JSON object.")
        used_sources: dict[str, str] = {}
        for canonical_field, source_header in explicit_mapping.items():
            clean_field = str(canonical_field).strip()
            if clean_field not in ASSET_ALL_COLUMNS:
                raise ValidationDomainError(
                    f"Unknown canonical asset field '{clean_field}' in column_mapping."
                )
            clean_src = "" if source_header is None else str(source_header).strip()
            if not clean_src:
                continue
            if clean_src not in header_to_index:
                raise ValidationDomainError(
                    f"Mapped column '{clean_src}' for '{clean_field}' does not exist "
                    "in the uploaded file header."
                )
            if clean_src in used_sources:
                raise ValidationDomainError(
                    f"Source column '{clean_src}' cannot be mapped to multiple fields "
                    f"('{used_sources[clean_src]}' and '{clean_field}')."
                )
            used_sources[clean_src] = clean_field
            resolved_mapping[clean_field] = clean_src
    else:
        for hdr in detected_headers:
            if not hdr:
                continue
            token = _normalize_header_token(hdr)
            canonical = _HEADER_ALIASES.get(token)
            if canonical and canonical not in resolved_mapping:
                resolved_mapping[canonical] = hdr

    index_map = {
        canonical: header_to_index[hdr]
        for canonical, hdr in resolved_mapping.items()
        if hdr in header_to_index
    }
    missing_required = [req for req in ASSET_REQUIRED_COLUMNS if req not in index_map]
    if missing_required:
        raise ValidationDomainError(
            "Missing required asset column mapping(s): "
            + ", ".join(missing_required)
            + "."
        )
    return resolved_mapping, index_map


def _read_cell(row: ParsedSheetRow, index_map: dict[str, int], field: str) -> Any:
    idx = index_map.get(field)
    if idx is None or idx >= len(row.values):
        return None
    return row.values[idx]


def _parse_optional_date(raw_val: Any, *, field_name: str) -> date | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, datetime):
        return raw_val.date()
    if isinstance(raw_val, date):
        return raw_val
    text = str(raw_val).strip()
    if not text:
        return None
    parsed = parse_date(text)
    if parsed is None:
        raise ValueError(f"{field_name} must use YYYY-MM-DD format (got '{text}').")
    return parsed


def _parse_optional_paise(raw_val: Any) -> int | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, bool):
        raise ValueError("purchase_cost_paise must be a non-negative integer.")
    if isinstance(raw_val, int):
        val = raw_val
    elif isinstance(raw_val, float):
        if not raw_val.is_integer():
            raise ValueError("purchase_cost_paise must be an integer (paise).")
        val = int(raw_val)
    else:
        text = str(raw_val).strip().replace(",", "")
        if not text:
            return None
        if text.startswith("-"):
            raise ValueError("purchase_cost_paise cannot be negative.")
        if not text.isdigit():
            raise ValueError(
                f"purchase_cost_paise must be a non-negative integer (got '{text}')."
            )
        val = int(text)
    if val < 0:
        raise ValueError("purchase_cost_paise cannot be negative.")
    return val


def _parse_bool_flag(raw_val: Any, *, default: bool = True) -> bool:
    if raw_val is None or raw_val == "":
        return default
    if isinstance(raw_val, bool):
        return raw_val
    if isinstance(raw_val, (int, float)) and raw_val in {0, 1}:
        return bool(int(raw_val))
    token = str(raw_val).strip().lower()
    if not token:
        return default
    if token in {"true", "1", "yes", "y"}:
        return True
    if token in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"is_bookable must be true/false or yes/no (got '{raw_val}').")


def _build_asset_validation_lookups(
    *,
    tenant_id: uuid.UUID,
    rows: tuple[ParsedSheetRow, ...],
    index_map: dict[str, int],
) -> dict[str, Any]:
    campuses_by_id: dict[uuid.UUID, Campus] = {}
    campuses_by_code: dict[str, Campus] = {}
    for campus in Campus.objects.for_tenant(tenant_id):
        campuses_by_id[campus.id] = campus
        campuses_by_code[campus.code.strip().upper()] = campus

    labs_by_code: dict[str, list[Laboratory]] = {}
    for lab in Laboratory.objects.for_tenant(tenant_id):
        labs_by_code.setdefault(lab.code.strip().upper(), []).append(lab)

    categories_by_code: dict[str, AssetCategory] = {
        cat.code.strip().upper(): cat
        for cat in AssetCategory.objects.for_tenant(tenant_id).filter(is_active=True)
    }

    suppliers_by_id: dict[uuid.UUID, Supplier] = {}
    suppliers_by_name: dict[str, list[Supplier]] = {}
    for sup in Supplier.objects.for_tenant(tenant_id).filter(is_active=True):
        suppliers_by_id[sup.id] = sup
        suppliers_by_name.setdefault(sup.name.strip().lower(), []).append(sup)

    candidate_codes: set[str] = set()
    for row in rows:
        raw_code = _cell_to_clean_str(_read_cell(row, index_map, "asset_code"))
        if raw_code:
            candidate_codes.add(raw_code.upper())
            candidate_codes.add(raw_code)
            candidate_codes.add(raw_code.lower())

    existing_asset_codes: set[str] = set()
    if candidate_codes:
        existing_asset_codes = {
            code.strip().upper()
            for code in Asset.objects.for_tenant(tenant_id)
            .filter(asset_code__in=candidate_codes)
            .values_list("asset_code", flat=True)
        }

    return {
        "campuses_by_id": campuses_by_id,
        "campuses_by_code": campuses_by_code,
        "labs_by_code": labs_by_code,
        "categories_by_code": categories_by_code,
        "suppliers_by_id": suppliers_by_id,
        "suppliers_by_name": suppliers_by_name,
        "existing_asset_codes": existing_asset_codes,
    }


def _validate_single_asset_row(
    *,
    row: ParsedSheetRow,
    index_map: dict[str, int],
    lookups: dict[str, Any],
    seen_codes: dict[str, int],
    scope: ScopeResolver | None,
) -> ValidatedAssetRow | ImportRowError:
    raw_asset_code = _cell_to_clean_str(
        _read_cell(row, index_map, "asset_code")
    ).upper()
    raw_name = _cell_to_clean_str(_read_cell(row, index_map, "name"))
    raw_lab_code = _cell_to_clean_str(
        _read_cell(row, index_map, "laboratory_code")
    ).upper()
    raw_campus_code = _cell_to_clean_str(
        _read_cell(row, index_map, "campus_code")
    ).upper()
    raw_cat_code = _cell_to_clean_str(
        _read_cell(row, index_map, "category_code")
    ).upper()
    preview = f"{raw_asset_code or '-'} | {raw_name or '-'} | {raw_lab_code or '-'}"

    def _err(field: str, code: str, message: str) -> ImportRowError:
        return ImportRowError(
            row_number=row.row_number,
            asset_code=raw_asset_code,
            field=field,
            error_code=code,
            message=message,
            raw_preview=preview,
        )

    if not raw_asset_code or len(raw_asset_code) > 64:
        return _err(
            "asset_code", "INVALID_ASSET_CODE", "asset_code must be 1-64 chars."
        )
    if raw_asset_code in seen_codes:
        first_row = seen_codes[raw_asset_code]
        return _err(
            "asset_code",
            "DUPLICATE_IN_FILE",
            f"Duplicate asset_code '{raw_asset_code}' (first seen on row {first_row}).",
        )
    if raw_asset_code in lookups["existing_asset_codes"]:
        return _err(
            "asset_code",
            "DUPLICATE_ASSET_CODE",
            f"Asset code '{raw_asset_code}' already exists in this tenant.",
        )

    if not raw_name or len(raw_name) > 200:
        return _err("name", "INVALID_NAME", "name must be 1-200 characters.")

    if not raw_lab_code:
        return _err(
            "laboratory_code", "MISSING_LABORATORY", "laboratory_code is required."
        )

    matching_labs: list[Laboratory] = list(
        lookups["labs_by_code"].get(raw_lab_code, [])
    )
    if raw_campus_code:
        campus = lookups["campuses_by_code"].get(raw_campus_code)
        if campus is None:
            return _err(
                "campus_code",
                "UNKNOWN_CAMPUS",
                f"Campus code '{raw_campus_code}' was not found.",
            )
        matching_labs = [lab for lab in matching_labs if lab.campus_id == campus.id]

    if not matching_labs:
        return _err(
            "laboratory_code",
            "UNKNOWN_LABORATORY",
            f"Laboratory code '{raw_lab_code}' was not found"
            + (f" under campus '{raw_campus_code}'." if raw_campus_code else "."),
        )
    if len(matching_labs) > 1:
        return _err(
            "laboratory_code",
            "AMBIGUOUS_LABORATORY",
            f"Laboratory code '{raw_lab_code}' matches multiple campuses; "
            "provide campus_code to disambiguate.",
        )

    lab = matching_labs[0]
    if lab.status == LaboratoryStatus.INACTIVE:
        return _err(
            "laboratory_code",
            "INACTIVE_LABORATORY",
            f"Laboratory '{lab.code}' is INACTIVE and cannot receive imported assets.",
        )
    if scope is not None and not scope.allows_location(
        campus_id=lab.campus_id, department_id=lab.department_id
    ):
        return _err(
            "laboratory_code",
            "SCOPE_DENIED",
            f"Laboratory '{lab.code}' lies outside your institutional access scope.",
        )

    if not raw_cat_code:
        return _err("category_code", "MISSING_CATEGORY", "category_code is required.")
    category = lookups["categories_by_code"].get(raw_cat_code)
    if category is None:
        return _err(
            "category_code",
            "UNKNOWN_CATEGORY",
            f"Active asset category '{raw_cat_code}' was not found.",
        )

    raw_supplier_id = _cell_to_clean_str(_read_cell(row, index_map, "supplier_id"))
    raw_supplier_name = _cell_to_clean_str(_read_cell(row, index_map, "supplier_name"))
    resolved_supplier_id: uuid.UUID | None = None
    if raw_supplier_id:
        try:
            sup_uuid = uuid.UUID(raw_supplier_id)
        except ValueError:
            return _err(
                "supplier_id",
                "INVALID_SUPPLIER_ID",
                f"supplier_id '{raw_supplier_id}' is not a valid UUID.",
            )
        sup_obj = lookups["suppliers_by_id"].get(sup_uuid)
        if sup_obj is None:
            return _err(
                "supplier_id",
                "UNKNOWN_SUPPLIER",
                f"Active supplier '{raw_supplier_id}' was not found.",
            )
        if (
            raw_supplier_name
            and sup_obj.name.strip().lower() != raw_supplier_name.lower()
        ):
            return _err(
                "supplier_name",
                "CONFLICTING_SUPPLIER",
                "supplier_id and supplier_name refer to different suppliers.",
            )
        resolved_supplier_id = sup_obj.id
    elif raw_supplier_name:
        matches = lookups["suppliers_by_name"].get(raw_supplier_name.lower(), [])
        if not matches:
            return _err(
                "supplier_name",
                "UNKNOWN_SUPPLIER",
                f"Active supplier '{raw_supplier_name}' was not found.",
            )
        if len(matches) > 1:
            return _err(
                "supplier_name",
                "AMBIGUOUS_SUPPLIER",
                f"Multiple active suppliers match '{raw_supplier_name}'; "
                "specify supplier_id instead.",
            )
        resolved_supplier_id = matches[0].id

    manufacturer = _cell_to_clean_str(_read_cell(row, index_map, "manufacturer"))
    if len(manufacturer) > 120:
        return _err(
            "manufacturer", "MAX_LENGTH", "manufacturer cannot exceed 120 characters."
        )
    model_number = _cell_to_clean_str(_read_cell(row, index_map, "model_number"))
    if len(model_number) > 120:
        return _err(
            "model_number", "MAX_LENGTH", "model_number cannot exceed 120 characters."
        )
    serial_number = _cell_to_clean_str(_read_cell(row, index_map, "serial_number"))
    if len(serial_number) > 120:
        return _err(
            "serial_number",
            "MAX_LENGTH",
            "serial_number cannot exceed 120 characters.",
        )
    specifications = _cell_to_clean_str(_read_cell(row, index_map, "specifications"))
    if len(specifications) > 5000:
        return _err(
            "specifications",
            "MAX_LENGTH",
            "specifications cannot exceed 5000 characters.",
        )

    try:
        purchase_date = _parse_optional_date(
            _read_cell(row, index_map, "purchase_date"), field_name="purchase_date"
        )
    except ValueError as exc:
        return _err("purchase_date", "INVALID_DATE", str(exc))

    try:
        warranty_expiry = _parse_optional_date(
            _read_cell(row, index_map, "warranty_expiry"), field_name="warranty_expiry"
        )
    except ValueError as exc:
        return _err("warranty_expiry", "INVALID_DATE", str(exc))

    if purchase_date and warranty_expiry and warranty_expiry < purchase_date:
        return _err(
            "warranty_expiry",
            "INVALID_DATE_RANGE",
            "warranty_expiry cannot precede purchase_date.",
        )

    try:
        purchase_cost_paise = _parse_optional_paise(
            _read_cell(row, index_map, "purchase_cost_paise")
        )
    except ValueError as exc:
        return _err("purchase_cost_paise", "INVALID_COST", str(exc))

    raw_condition = _cell_to_clean_str(_read_cell(row, index_map, "condition")).upper()
    condition = raw_condition or AssetCondition.GOOD
    if condition not in AssetCondition.values:
        return _err(
            "condition",
            "INVALID_CONDITION",
            f"Unsupported asset condition '{condition}'.",
        )

    raw_status = _cell_to_clean_str(
        _read_cell(row, index_map, "operational_status")
    ).upper()
    operational_status = raw_status or AssetOperationalStatus.ACTIVE
    if operational_status not in AssetOperationalStatus.values:
        return _err(
            "operational_status",
            "INVALID_OPERATIONAL_STATUS",
            f"Unsupported operational_status '{operational_status}'.",
        )

    try:
        is_bookable = _parse_bool_flag(
            _read_cell(row, index_map, "is_bookable"), default=True
        )
    except ValueError as exc:
        return _err("is_bookable", "INVALID_BOOLEAN", str(exc))

    raw_mode = _cell_to_clean_str(_read_cell(row, index_map, "booking_mode")).upper()
    booking_mode = raw_mode or AssetBookingMode.FOLLOW_LAB_LOCK
    if booking_mode not in AssetBookingMode.values:
        return _err(
            "booking_mode",
            "INVALID_BOOKING_MODE",
            f"Unsupported booking_mode '{booking_mode}'.",
        )

    seen_codes[raw_asset_code] = row.row_number
    return ValidatedAssetRow(
        row_number=row.row_number,
        campus_id=lab.campus_id,
        department_id=lab.department_id,
        laboratory_id=lab.id,
        laboratory_code=lab.code,
        category_id=category.id,
        category_code=category.code,
        supplier_id=resolved_supplier_id,
        asset_code=raw_asset_code,
        name=raw_name,
        manufacturer=manufacturer,
        model_number=model_number,
        serial_number=serial_number,
        purchase_date=purchase_date,
        purchase_cost_paise=purchase_cost_paise,
        warranty_expiry=warranty_expiry,
        condition=condition,
        operational_status=operational_status,
        is_bookable=is_bookable,
        booking_mode=booking_mode,
        specifications=specifications,
    )


def _validate_asset_rows(
    *,
    tenant_id: uuid.UUID,
    parsed: ParsedTabularFile,
    column_mapping: dict[str, str] | None,
    scope: ScopeResolver | None,
) -> tuple[
    dict[str, str],
    list[ValidatedAssetRow],
    list[ImportRowError],
    list[dict[str, str]],
]:
    resolved_mapping, index_map = _resolve_column_indices(
        detected_headers=parsed.detected_headers,
        explicit_mapping=column_mapping,
    )
    lookups = _build_asset_validation_lookups(
        tenant_id=tenant_id, rows=parsed.rows, index_map=index_map
    )

    valid_rows: list[ValidatedAssetRow] = []
    errors: list[ImportRowError] = []
    seen_codes: dict[str, int] = {}
    scope_target_pairs: set[tuple[str, str]] = set()

    for row in parsed.rows:
        outcome = _validate_single_asset_row(
            row=row,
            index_map=index_map,
            lookups=lookups,
            seen_codes=seen_codes,
            scope=scope,
        )
        if isinstance(outcome, ImportRowError):
            errors.append(outcome)
        else:
            valid_rows.append(outcome)
            scope_target_pairs.add((str(outcome.campus_id), str(outcome.department_id)))

    scope_targets = [
        {"campus_id": cid, "department_id": did}
        for cid, did in sorted(scope_target_pairs)
    ]
    return resolved_mapping, valid_rows, errors, scope_targets


def _build_quota_preview(
    *,
    tenant_id: uuid.UUID,
    billable_valid_count: int,
) -> dict[str, Any]:
    current_usage = count_non_retired_assets(tenant_id=tenant_id)
    projected_usage = current_usage + billable_valid_count
    would_exceed = False
    limit_value: int | None = None
    quota_message = ""
    if get_commercial_quota_provider() is not None:
        try:
            with quota_fail_closed_scope(True):
                assert_entitlement_quota(
                    tenant_id=tenant_id,
                    entitlement_key=ASSET_QUOTA_KEY,
                    requested_delta=billable_valid_count,
                    lock_for_update=False,
                    verify_within_limit=True,
                    allow_write_restricted=True,
                )
        except LabOpsAPIError as exc:
            would_exceed = True
            quota_message = str(exc.detail)
            raw_limit = exc.details.get("limit_value")
            if isinstance(raw_limit, int):
                limit_value = raw_limit
    return {
        "quota_key": ASSET_QUOTA_KEY,
        "current_usage": current_usage,
        "incoming_billable_count": billable_valid_count,
        "projected_usage": projected_usage,
        "limit_value": limit_value,
        "would_exceed": would_exceed,
        "message": quota_message,
    }


def _store_error_csv_if_needed(
    *,
    tenant_id: uuid.UUID,
    job: ImportJob,
    errors: list[ImportRowError],
    summary: dict[str, Any],
) -> uuid.UUID | None:
    if not errors:
        return None
    csv_bytes = render_csv_bytes(
        headers=[
            "row_number",
            "asset_code",
            "field",
            "error_code",
            "message",
            "raw_preview",
        ],
        rows=[
            [
                err.row_number,
                err.asset_code,
                err.field,
                err.error_code,
                err.message,
                err.raw_preview,
            ]
            for err in errors
        ],
    )
    try:
        err_file = store_generated_file(
            tenant_id=tenant_id,
            module=DocumentModule.LABOPS,
            resource_type="import_error_reports",
            original_filename=f"asset-import-errors-{job.id}.csv",
            mime_type="text/csv",
            content=csv_bytes,
            uploaded_by_membership_id=job.initiated_by_membership_id,
        )
        return err_file.id
    except ServiceUnavailableDomainError:
        if get_object_storage_config() is not None:
            raise
        summary["error_report_note"] = (
            "Error CSV download requires object storage configuration."
        )
        return None


def mark_import_job_failed(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    message: str,
    existing_summary: dict[str, Any] | None = None,
    reset_counts: bool = False,
    skip_statuses: frozenset[str] | set[str] | tuple[str, ...] = (
        ImportJobStatus.COMPLETED,
    ),
    audit_action: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_membership_id: uuid.UUID | None = None,
    audit_changes: dict[str, Any] | None = None,
) -> ImportJob | None:
    """Safely transition eligible ImportJob to FAILED unless protected by status."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        locked = cast(
            ImportJob | None,
            ImportJob.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=job_id)
            .first(),
        )
        if locked is None or locked.status in skip_statuses:
            return locked
        summary = (
            dict(existing_summary)
            if existing_summary is not None
            else (
                dict(locked.error_summary)
                if isinstance(locked.error_summary, dict)
                else {}
            )
        )
        summary["fatal_error"] = message
        locked.status = ImportJobStatus.FAILED
        locked.error_summary = summary
        locked.completed_at = timezone.now()
        update_fields = ["status", "error_summary", "completed_at"]
        if reset_counts:
            locked.total_rows = 0
            locked.valid_rows = 0
            locked.imported_rows = 0
            locked.failed_rows = 0
            locked.error_report_file_id = None
            update_fields.extend(
                [
                    "total_rows",
                    "valid_rows",
                    "imported_rows",
                    "failed_rows",
                    "error_report_file_id",
                ]
            )
        locked.save(update_fields=update_fields)
        if audit_action:
            resolved_changes: dict[str, Any] = {
                "import_type": locked.import_type,
                "status": ImportJobStatus.FAILED,
                "reason": message,
            }
            if audit_changes:
                resolved_changes.update(audit_changes)
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action=audit_action,
                resource_type="import_job",
                resource_id=locked.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                changes=resolved_changes,
            )
        return locked


def _persist_failed_validation(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    message: str,
    existing_summary: dict[str, Any],
) -> ImportJob | None:
    return mark_import_job_failed(
        tenant_id=tenant_id,
        job_id=job_id,
        message=message,
        existing_summary=existing_summary,
        reset_counts=True,
    )


def _validate_assets_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    column_mapping: dict[str, str] | None = None,
    scope: ScopeResolver | None = None,
) -> ImportJob:
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_import_write_scope_not_owned_only(
        scope=scope, action_label="Confirming bulk asset imports"
    )
    with transaction.atomic():
        job = cast(
            ImportJob | None,
            ImportJob.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=job_id)
            .first(),
        )
        if job is None:
            raise ResourceNotFoundDomainError("Import job was not found.")
        if not import_job_allowed_in_scope(
            tenant_id=validated_tenant, job=job, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Validating this import job lies outside your institutional scope."
            )
        if job.status in {ImportJobStatus.IMPORTING, ImportJobStatus.COMPLETED}:
            raise InvalidStateTransitionError(
                f"Import job in status '{job.status}' cannot be re-validated."
            )

        existing_summary = (
            dict(job.error_summary) if isinstance(job.error_summary, dict) else {}
        )
        effective_mapping = (
            column_mapping
            if column_mapping is not None
            else existing_summary.get("column_mapping")
        )
        job.status = ImportJobStatus.VALIDATING
        job.error_report_file_id = None
        job.completed_at = None
        job.save(update_fields=["status", "error_report_file_id", "completed_at"])

    try:
        file_rec, raw_bytes = read_available_file_bytes(
            tenant_id=validated_tenant,
            file_record_id=job.source_file_id,
            required_module=DocumentModule.LABOPS,
            max_bytes=MAX_IMPORT_FILE_BYTES,
        )
        parsed = _parse_tabular_payload(file_record=file_rec, raw_bytes=raw_bytes)
        resolved_mapping, valid_rows, errors, scope_targets = _validate_asset_rows(
            tenant_id=validated_tenant,
            parsed=parsed,
            column_mapping=effective_mapping,
            scope=scope,
        )
    except LabOpsAPIError as exc:
        msg = str(exc.detail)
        existing_summary["fatal_error"] = msg
        if isinstance(effective_mapping, dict):
            existing_summary["column_mapping"] = effective_mapping
        _persist_failed_validation(
            tenant_id=validated_tenant,
            job_id=job.id,
            message=msg,
            existing_summary=existing_summary,
        )
        raise

    billable_valid_count = sum(
        1 for r in valid_rows if r.operational_status not in RETIRED_ASSET_STATUSES
    )
    quota_preview = _build_quota_preview(
        tenant_id=validated_tenant,
        billable_valid_count=billable_valid_count,
    )

    summary: dict[str, Any] = {
        "file_format": parsed.file_format,
        "detected_headers": list(parsed.detected_headers),
        "column_mapping": resolved_mapping,
        "scope_targets": scope_targets,
        "quota_preview": quota_preview,
        "sample_valid_rows": [
            r.to_sample_dict() for r in valid_rows[:MAX_PREVIEW_SAMPLE_ROWS]
        ],
        "errors": [e.to_dict() for e in errors[:MAX_STORED_ERRORS]],
        "errors_truncated": len(errors) > MAX_STORED_ERRORS,
    }
    err_file_id = _store_error_csv_if_needed(
        tenant_id=validated_tenant,
        job=job,
        errors=errors,
        summary=summary,
    )

    with transaction.atomic():
        locked = cast(
            ImportJob,
            ImportJob.objects.for_tenant(validated_tenant)
            .select_for_update()
            .get(id=job.id),
        )
        locked.status = ImportJobStatus.PREVIEW_READY
        locked.total_rows = len(parsed.rows)
        locked.valid_rows = len(valid_rows)
        locked.imported_rows = 0
        locked.failed_rows = len(errors)
        locked.error_report_file_id = err_file_id
        locked.error_summary = summary
        locked.completed_at = None
        locked.save(
            update_fields=[
                "status",
                "total_rows",
                "valid_rows",
                "imported_rows",
                "failed_rows",
                "error_report_file_id",
                "error_summary",
                "completed_at",
            ]
        )
        return locked


def _execute_assets_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    skip_invalid_rows: bool = False,
    scope: ScopeResolver | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_membership_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> ImportJob:
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_import_write_scope_not_owned_only(
        scope=scope, action_label="Executing bulk asset imports"
    )

    with transaction.atomic():
        job = cast(
            ImportJob | None,
            ImportJob.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=job_id)
            .first(),
        )
        if job is None:
            raise ResourceNotFoundDomainError("Import job was not found.")
        if not import_job_allowed_in_scope(
            tenant_id=validated_tenant, job=job, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Executing this import job lies outside your institutional scope."
            )
        if job.status == ImportJobStatus.COMPLETED:
            return job
        if job.status not in {ImportJobStatus.PREVIEW_READY, ImportJobStatus.IMPORTING}:
            raise InvalidStateTransitionError(
                f"Import job must be PREVIEW_READY before confirmation "
                f"(current status: '{job.status}')."
            )

        summary = dict(job.error_summary) if isinstance(job.error_summary, dict) else {}
        column_mapping = (
            summary.get("column_mapping")
            if isinstance(summary.get("column_mapping"), dict)
            else None
        )

        file_rec, raw_bytes = read_available_file_bytes(
            tenant_id=validated_tenant,
            file_record_id=job.source_file_id,
            required_module=DocumentModule.LABOPS,
            max_bytes=MAX_IMPORT_FILE_BYTES,
        )
        parsed = _parse_tabular_payload(file_record=file_rec, raw_bytes=raw_bytes)
        _, valid_rows, errors, scope_targets = _validate_asset_rows(
            tenant_id=validated_tenant,
            parsed=parsed,
            column_mapping=column_mapping,
            scope=scope,
        )
        if errors and not skip_invalid_rows:
            raise ValidationDomainError(
                f"Import job has {len(errors)} validation error(s). Resolve source "
                "errors or pass skip_invalid_rows=true to import valid rows only.",
                details={"failed_rows": len(errors), "valid_rows": len(valid_rows)},
            )
        if not valid_rows:
            raise ValidationDomainError(
                "Import job contains zero valid asset rows to commit."
            )

        billable_count = sum(
            1 for r in valid_rows if r.operational_status not in RETIRED_ASSET_STATUSES
        )
        assert_labops_quota(
            tenant_id=validated_tenant,
            entitlement_key=ASSET_QUOTA_KEY,
            requested_delta=billable_count,
        )

        # Acquire shared lock/check against concurrent inserts of same asset codes.
        candidate_codes = [row.asset_code for row in valid_rows]
        existing_conflicts = list(
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_code__in=candidate_codes)
            .values_list("asset_code", flat=True)
        )
        if existing_conflicts:
            conflict_code = existing_conflicts[0]
            raise DuplicateResourceError(
                f"Asset code '{conflict_code}' was created concurrently before commit; "
                "the entire batch was rolled back.",
                details={"conflicting_asset_code": conflict_code},
            )

        effective_actor_membership = (
            actor_membership_id or job.initiated_by_membership_id
        )
        used_qr: set[str] = set()
        assets_to_create: list[Asset] = []
        history_to_create: list[AssetStatusHistory] = []
        now = timezone.now()

        for row in valid_rows:
            qr = generate_opaque_qr_identifier()
            while qr in used_qr:
                qr = generate_opaque_qr_identifier()
            used_qr.add(qr)

            asset_id = generate_uuid7()
            assets_to_create.append(
                Asset(
                    id=asset_id,
                    tenant_id=validated_tenant,
                    campus_id=row.campus_id,
                    department_id=row.department_id,
                    laboratory_id=row.laboratory_id,
                    category_id=row.category_id,
                    supplier_id=row.supplier_id,
                    asset_code=row.asset_code,
                    name=row.name,
                    manufacturer=row.manufacturer,
                    model_number=row.model_number,
                    serial_number=row.serial_number,
                    purchase_date=row.purchase_date,
                    purchase_cost_paise=row.purchase_cost_paise,
                    warranty_expiry=row.warranty_expiry,
                    condition=row.condition,
                    operational_status=row.operational_status,
                    qr_identifier=qr,
                    is_bookable=row.is_bookable,
                    booking_mode=row.booking_mode,
                    specifications=row.specifications,
                    created_by_membership_id=effective_actor_membership,
                )
            )
            history_to_create.append(
                AssetStatusHistory(
                    tenant_id=validated_tenant,
                    asset_id=asset_id,
                    from_status=None,
                    to_status=row.operational_status,
                    from_condition=None,
                    to_condition=row.condition,
                    changed_by_membership_id=effective_actor_membership,
                    reason=f"Bulk asset import (job {job.id})",
                    changed_at=now,
                )
            )

        try:
            with transaction.atomic():
                Asset.objects.bulk_create(assets_to_create)
                AssetStatusHistory.objects.bulk_create(history_to_create)
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Bulk asset insert collided with an existing asset code or QR; "
                "all changes were rolled back atomically."
            ) from exc

        summary["scope_targets"] = scope_targets
        summary["skip_invalid_rows"] = bool(skip_invalid_rows)
        summary["quota_preview"] = _build_quota_preview(
            tenant_id=validated_tenant, billable_valid_count=0
        )
        job.status = ImportJobStatus.COMPLETED
        job.total_rows = len(parsed.rows)
        job.valid_rows = len(valid_rows)
        job.imported_rows = len(assets_to_create)
        job.failed_rows = len(errors)
        job.error_summary = summary
        job.completed_at = now
        job.save(
            update_fields=[
                "status",
                "total_rows",
                "valid_rows",
                "imported_rows",
                "failed_rows",
                "error_summary",
                "completed_at",
            ]
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.import.completed",
            resource_type="import_job",
            resource_id=job.id,
            actor_user_id=actor_user_id,
            actor_membership_id=effective_actor_membership,
            changes={
                "import_type": job.import_type,
                "total_rows": job.total_rows,
                "valid_rows": job.valid_rows,
                "imported_rows": job.imported_rows,
                "failed_rows": job.failed_rows,
                "skip_invalid_rows": bool(skip_invalid_rows),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        recipient_set: list[uuid.UUID] = []
        seen_recipients: set[uuid.UUID] = set()
        location_pairs = sorted(
            {(r.campus_id, r.department_id) for r in valid_rows},
            key=lambda pair: (str(pair[0]), str(pair[1])),
        )
        for c_id, d_id in location_pairs:
            for mid in resolve_scoped_lab_recipients(
                tenant_id=validated_tenant,
                campus_id=c_id,
                department_id=d_id,
                permission_codes=("labops.assets.import",),
                explicit_membership_ids=(job.initiated_by_membership_id,),
            ):
                if mid not in seen_recipients:
                    seen_recipients.add(mid)
                    recipient_set.append(mid)
        recipients = recipient_set
        OutboxService.publish(
            event_type="labops.import.completed",
            aggregate_type="import_job",
            aggregate_id=job.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=effective_actor_membership,
            data={
                "import_job_id": str(job.id),
                "import_type": job.import_type,
                "imported_rows": job.imported_rows,
                "failed_rows": job.failed_rows,
                "total_rows": job.total_rows,
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": "/labops/assets/import",
            },
            idempotency_key=f"imp_done:{job.id}",
        )
        return job


register_importer(
    ImporterSpec(
        import_type=IMPORT_TYPE_ASSETS,
        required_columns=ASSET_REQUIRED_COLUMNS,
        optional_columns=ASSET_OPTIONAL_COLUMNS,
        validate_handler=_validate_assets_import_job,
        execute_handler=_execute_assets_import_job,
    )
)


def _assert_import_write_scope_not_owned_only(
    *, scope: ScopeResolver | None, action_label: str
) -> None:
    if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            f"{action_label} requires department, campus, or tenant scope."
        )


def _enqueue_import_celery_task(
    *,
    tenant_id: uuid.UUID,
    task_name: str,
    args: list[Any],
    job_id: uuid.UUID,
) -> None:
    try:
        celery_app.send_task(task_name, args=args, queue="imports_exports")
    except Exception:
        logger.warning(
            "Unable to enqueue Celery task %s for import_job id=%s.",
            task_name,
            job_id,
        )
        try:
            ctx = (
                nullcontext()
                if active_tenant_id() == tenant_id
                else tenant_context(tenant_id)
            )
            with ctx:
                mark_import_job_failed(
                    tenant_id=tenant_id,
                    job_id=job_id,
                    message=(
                        "Background import worker queue is unavailable; "
                        "please retry this job."
                    ),
                    reset_counts=False,
                )
        except Exception:
            logger.exception(
                "Unable to transition unqueued import_job id=%s to FAILED.",
                job_id,
            )


def create_import_job(
    *,
    tenant_id: uuid.UUID,
    import_type: str = IMPORT_TYPE_ASSETS,
    source_file_id: uuid.UUID,
    column_mapping: dict[str, str] | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    run_async: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> ImportJob:
    """Register an ImportJob for a confirmed CSV/XLSX FileRecord and validate."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_import_write_scope_not_owned_only(
        scope=scope, action_label="Creating bulk asset imports"
    )
    spec = get_importer_spec(import_type)

    with transaction.atomic():
        file_rec = validate_labops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=source_file_id,
            scope=scope,
            actor_membership_id=actor_membership_id,
            allowed_extensions=ASSET_IMPORT_ALLOWED_EXTENSIONS,
            lock_file_record=True,
        )
        initial_summary: dict[str, Any] = {
            "initiated_by_user_id": str(actor_user_id),
        }
        if column_mapping is not None:
            initial_summary["column_mapping"] = dict(column_mapping)

        job = cast(
            ImportJob,
            ImportJob.objects.create(
                tenant_id=validated_tenant,
                import_type=spec.import_type,
                source_file_id=file_rec.id,
                initiated_by_membership_id=actor_membership_id,
                status=ImportJobStatus.VALIDATING,
                error_summary=initial_summary,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.import.created",
            resource_type="import_job",
            resource_id=job.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "import_type": spec.import_type,
                "source_file_id": str(file_rec.id),
                "filename": file_rec.original_filename,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if run_async:
            transaction.on_commit(
                lambda: _enqueue_import_celery_task(
                    tenant_id=validated_tenant,
                    task_name="labops.validate_import_job",
                    args=[str(validated_tenant), str(job.id)],
                    job_id=job.id,
                )
            )
            return job

    return validate_import_job(
        tenant_id=validated_tenant,
        job_id=job.id,
        column_mapping=column_mapping,
        scope=scope,
    )


def validate_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    column_mapping: dict[str, str] | None = None,
    scope: ScopeResolver | None = None,
) -> ImportJob:
    """Validate or re-validate an ImportJob with optional column mapping overrides."""
    validated_tenant = require_matching_tenant(tenant_id)
    job = cast(
        ImportJob | None,
        ImportJob.objects.for_tenant(validated_tenant).filter(id=job_id).first(),
    )
    if job is None:
        raise ResourceNotFoundDomainError("Import job was not found.")
    spec = get_importer_spec(job.import_type)
    return spec.validate_handler(
        tenant_id=validated_tenant,
        job_id=job.id,
        column_mapping=column_mapping,
        scope=scope,
    )


def confirm_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    skip_invalid_rows: bool = False,
    run_async: bool = False,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> ImportJob:
    """Confirm a PREVIEW_READY ImportJob and atomically commit or queue on Celery."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_import_write_scope_not_owned_only(
        scope=scope, action_label="Confirming bulk asset imports"
    )
    with transaction.atomic():
        job = cast(
            ImportJob | None,
            ImportJob.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=job_id)
            .first(),
        )
        if job is None:
            raise ResourceNotFoundDomainError("Import job was not found.")
        if not import_job_allowed_in_scope(
            tenant_id=validated_tenant, job=job, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Confirming this import job lies outside your institutional scope."
            )
        if job.status == ImportJobStatus.COMPLETED:
            return job
        if job.status != ImportJobStatus.PREVIEW_READY:
            raise InvalidStateTransitionError(
                f"Import job must be PREVIEW_READY to confirm "
                f"(current status: '{job.status}')."
            )
        if job.valid_rows <= 0:
            raise ValidationDomainError(
                "Cannot confirm import job with zero valid rows."
            )
        if job.failed_rows > 0 and not skip_invalid_rows:
            raise ValidationDomainError(
                f"Import job has {job.failed_rows} invalid row(s); fix the errors "
                "or enable skip_invalid_rows=true to import only valid rows."
            )

        if run_async:
            summary = (
                dict(job.error_summary) if isinstance(job.error_summary, dict) else {}
            )
            summary["skip_invalid_rows"] = bool(skip_invalid_rows)
            summary["confirmed_by_membership_id"] = str(actor_membership_id)
            summary["confirmed_by_user_id"] = str(actor_user_id)
            job.status = ImportJobStatus.IMPORTING
            job.error_summary = summary
            job.save(update_fields=["status", "error_summary"])
            transaction.on_commit(
                lambda: _enqueue_import_celery_task(
                    tenant_id=validated_tenant,
                    task_name="labops.execute_import_job",
                    args=[
                        str(validated_tenant),
                        str(job.id),
                        bool(skip_invalid_rows),
                        str(actor_user_id),
                        str(actor_membership_id),
                    ],
                    job_id=job.id,
                )
            )
            return job

    return execute_import_job(
        tenant_id=validated_tenant,
        job_id=job_id,
        skip_invalid_rows=skip_invalid_rows,
        scope=scope,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def execute_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    skip_invalid_rows: bool = False,
    scope: ScopeResolver | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_membership_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> ImportJob:
    """Dispatch atomic batch execution for the registered ImportJob entity."""
    validated_tenant = require_matching_tenant(tenant_id)
    job = cast(
        ImportJob | None,
        ImportJob.objects.for_tenant(validated_tenant).filter(id=job_id).first(),
    )
    if job is None:
        raise ResourceNotFoundDomainError("Import job was not found.")
    spec = get_importer_spec(job.import_type)
    return spec.execute_handler(
        tenant_id=validated_tenant,
        job_id=job.id,
        skip_invalid_rows=skip_invalid_rows,
        scope=scope,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def retry_import_job(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    column_mapping: dict[str, str] | None = None,
    scope: ScopeResolver | None,
) -> ImportJob:
    """Re-validate a FAILED or PREVIEW_READY ImportJob safely."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_import_write_scope_not_owned_only(
        scope=scope, action_label="Retrying bulk asset imports"
    )
    job = cast(
        ImportJob | None,
        ImportJob.objects.for_tenant(validated_tenant).filter(id=job_id).first(),
    )
    if job is None:
        raise ResourceNotFoundDomainError("Import job was not found.")
    if not import_job_allowed_in_scope(
        tenant_id=validated_tenant, job=job, scope=scope
    ):
        raise PermissionDeniedDomainError(
            "Retrying this import job lies outside your institutional scope."
        )
    if job.status not in {ImportJobStatus.FAILED, ImportJobStatus.PREVIEW_READY}:
        raise InvalidStateTransitionError(
            f"Only FAILED or PREVIEW_READY import jobs can be retried "
            f"(current status: '{job.status}')."
        )
    return validate_import_job(
        tenant_id=validated_tenant,
        job_id=job.id,
        column_mapping=column_mapping,
        scope=scope,
    )


def generate_asset_import_template(
    *, file_format: str = "csv"
) -> tuple[bytes, str, str]:
    """Generate formula-safe CSV or XLSX starter template for asset bulk imports."""
    clean_fmt = (file_format or "csv").strip().lower()
    headers = list(ASSET_ALL_COLUMNS)
    sample_row = [
        "EQP-2026-001",
        "Digital Storage Oscilloscope",
        "ECE-LAB-101",
        "ELECTRONICS",
        "MAIN",
        "",
        "Tektronix India",
        "Tektronix",
        "TBS2104B",
        "SN-TBS-001",
        "2026-01-15",
        "14500000",
        "2029-01-14",
        "GOOD",
        "ACTIVE",
        "true",
        "FOLLOW_LAB_LOCK",
        "100 MHz, 4 Channels, 2 GS/s",
    ]
    if clean_fmt == "csv":
        payload = render_csv_bytes(headers=headers, rows=[sample_row])
        return payload, "text/csv; charset=utf-8", "labops-assets-import-template.csv"
    if clean_fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "Assets"
        ws.append(headers)
        ws.append(sample_row)
        out = io.BytesIO()
        wb.save(out)
        return (
            out.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "labops-assets-import-template.xlsx",
        )
    raise ValidationDomainError("Template format must be either 'csv' or 'xlsx'.")
