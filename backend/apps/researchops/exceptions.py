"""ResearchOps domain exceptions aligned with API_ERROR_HANDLING.md envelopes."""

from __future__ import annotations

from rest_framework import status

from apps.core.exceptions import LabOpsAPIError


class DuplicateResourceError(LabOpsAPIError):
    """Raised when a tenant-scoped natural identifier or unique link collides."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "DUPLICATE_RESOURCE"
    default_detail = "A resource with the same unique identifier already exists."


class InvalidStateTransitionError(LabOpsAPIError):
    """Raised when a project, milestone, or grant lifecycle transition is invalid."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "INVALID_STATE_TRANSITION"
    default_detail = "The requested lifecycle state transition is not permitted."


class GovernanceBlockerError(LabOpsAPIError):
    """Raised when a requested policy depends on an unresolved governance gate."""

    status_code = status.HTTP_403_FORBIDDEN
    default_code = "GOVERNANCE_POLICY_PENDING"
    default_detail = (
        "This operation is blocked pending Product Owner or specialist resolution."
    )
