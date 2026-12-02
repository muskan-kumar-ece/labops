"""Canonical LabOps domain enumerations (DATA_DICTIONARY.md §4.1-4.25, GOV-003/009)."""

from __future__ import annotations

from django.db import models


class LaboratoryStatus(models.TextChoices):
    """Operational availability states for physical laboratories (DD §4.2)."""

    ACTIVE = "ACTIVE", "Active"
    UNDER_MAINTENANCE = "UNDER_MAINTENANCE", "Under Maintenance"
    INACTIVE = "INACTIVE", "Inactive"


class AssetCondition(models.TextChoices):
    """Physical condition rating scale for laboratory equipment (DD §4.4)."""

    EXCELLENT = "EXCELLENT", "Excellent"
    GOOD = "GOOD", "Good"
    FAIR = "FAIR", "Fair"
    POOR = "POOR", "Poor"
    DAMAGED = "DAMAGED", "Damaged"


class AssetOperationalStatus(models.TextChoices):
    """Asset lifecycle states enforcing non-retired quota rules (ADR-011, GOV-003)."""

    ACTIVE = "ACTIVE", "Active"
    UNDER_MAINTENANCE = "UNDER_MAINTENANCE", "Under Maintenance"
    INACTIVE = "INACTIVE", "Inactive"
    DECOMMISSIONED = "DECOMMISSIONED", "Decommissioned"
    DISPOSED = "DISPOSED", "Disposed"


RETIRED_ASSET_STATUSES: frozenset[str] = frozenset(
    {
        AssetOperationalStatus.DECOMMISSIONED,
        AssetOperationalStatus.DISPOSED,
    }
)


class AssetBookingMode(models.TextChoices):
    """Reservation concurrency policy relative to parent lab (GOV-009, ADR-011)."""

    FOLLOW_LAB_LOCK = "FOLLOW_LAB_LOCK", "Follow Parent Lab Lock (Default)"
    EXCLUSIVE_INDEPENDENT = "EXCLUSIVE_INDEPENDENT", "Exclusive Independent Booking"


class AssetDocumentType(models.TextChoices):
    """Supported attachment classifications linked to equipment assets (DD §4.5)."""

    MANUAL = "MANUAL", "Manual"
    INVOICE = "INVOICE", "Invoice"
    WARRANTY = "WARRANTY", "Warranty"
    DATASHEET = "DATASHEET", "Datasheet"
    PHOTO = "PHOTO", "Photo"
    OTHER = "OTHER", "Other"


class MaintenancePriority(models.TextChoices):
    """Corrective maintenance ticket urgency levels (DD §4.9)."""

    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"
    CRITICAL = "CRITICAL", "Critical"


class MaintenanceTicketStatus(models.TextChoices):
    """Corrective maintenance workflow states (DD §4.9)."""

    OPEN = "OPEN", "Open"
    IN_REVIEW = "IN_REVIEW", "In Review"
    ASSIGNED = "ASSIGNED", "Assigned"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    WAITING_PARTS = "WAITING_PARTS", "Waiting on Parts"
    RESOLVED = "RESOLVED", "Resolved"
    CLOSED = "CLOSED", "Closed"
    CANCELLED = "CANCELLED", "Cancelled"


class CalibrationResult(models.TextChoices):
    """Calibration outcome classifications (DD §4.14)."""

    PASS = "PASS", "Pass"  # noqa: S105
    FAIL = "FAIL", "Fail"
    CONDITIONAL = "CONDITIONAL", "Conditional"
    SCHEDULED = "SCHEDULED", "Scheduled"


class StockTransactionType(models.TextChoices):
    """Immutable inventory ledger movement types (DD §4.19)."""

    OPENING = "OPENING", "Opening Balance"
    RECEIPT = "RECEIPT", "Receipt"
    ISSUE = "ISSUE", "Issue"
    RETURN = "RETURN", "Return"
    ADJUSTMENT_IN = "ADJUSTMENT_IN", "Adjustment (+)"
    ADJUSTMENT_OUT = "ADJUSTMENT_OUT", "Adjustment (-)"
    TRANSFER_IN = "TRANSFER_IN", "Transfer In"
    TRANSFER_OUT = "TRANSFER_OUT", "Transfer Out"


class StockAdjustmentStatus(models.TextChoices):
    """Approval states for stock variance corrections (DD §4.20)."""

    PENDING = "PENDING", "Pending"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"


class BookingResourceType(models.TextChoices):
    """Mutually exclusive target resource classes for bookings (DD §4.23)."""

    LABORATORY = "LABORATORY", "Laboratory"
    ASSET = "ASSET", "Asset"


class BookingStatus(models.TextChoices):
    """Reservation lifecycle states backed by btree_gist overlap guards (DD §4.23)."""

    PENDING = "PENDING", "Pending Approval"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    CHECKED_IN = "CHECKED_IN", "Checked In"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


BLOCKING_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.APPROVED,
    BookingStatus.CHECKED_IN,
)


class BookingApprovalDecision(models.TextChoices):
    """Immutable decision audit choices for booking approvals (DD §4.24)."""

    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    CANCELLED = "CANCELLED", "Cancelled"


class ImportJobStatus(models.TextChoices):
    """Execution phases for async CSV/XLSX bulk import jobs (DD §4.25)."""

    VALIDATING = "VALIDATING", "Validating"
    PREVIEW_READY = "PREVIEW_READY", "Preview Ready"
    IMPORTING = "IMPORTING", "Importing"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"
