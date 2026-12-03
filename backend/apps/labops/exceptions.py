"""LabOps domain exceptions aligned with API_ERROR_HANDLING.md §2 envelopes."""

from __future__ import annotations

from rest_framework import status

from apps.core.exceptions import LabOpsAPIError


class ConcurrentModificationError(LabOpsAPIError):
    """Raised when expected_updated_at mismatches locked persisted state."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "OPTIMISTIC_CONCURRENCY_CONFLICT"
    default_detail = (
        "The resource was modified by another request. "
        "Refresh and retry with the latest expected_updated_at timestamp."
    )


class DuplicateResourceError(LabOpsAPIError):
    """Raised when a tenant-scoped natural code or key already exists."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "DUPLICATE_RESOURCE"
    default_detail = "A resource with the same unique identifier already exists."


class InvalidStateTransitionError(LabOpsAPIError):
    """Raised when an asset or laboratory lifecycle transition violates policy."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "INVALID_STATE_TRANSITION"
    default_detail = "The requested lifecycle state transition is not permitted."
