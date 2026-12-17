"""Canonical IndustryOps enumerations (DATA_DICTIONARY.md §6.1-§6.13)."""

from __future__ import annotations

from django.db import models


class CompanyStatus(models.TextChoices):
    """Relationship lifecycle states for partner companies (DD §6.1, M6-PO-04)."""

    PROSPECT = "PROSPECT", "Prospect"
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


BILLABLE_COMPANY_STATUSES: frozenset[str] = frozenset(
    {
        CompanyStatus.PROSPECT,
        CompanyStatus.ACTIVE,
    }
)


class InteractionType(models.TextChoices):
    """Partner communication & meeting channels (DATA_DICTIONARY §6.3)."""

    CALL = "CALL", "Call"
    EMAIL = "EMAIL", "Email"
    MEETING = "MEETING", "Meeting"
    CAMPUS_VISIT = "CAMPUS_VISIT", "Campus Visit"
    FOLLOW_UP = "FOLLOW_UP", "Follow Up"


class MouRenewalStatus(models.TextChoices):
    """MoU renewal negotiation status (DATA_DICTIONARY §6.4)."""

    NOT_STARTED = "NOT_STARTED", "Not Started"
    IN_RENEWAL = "IN_RENEWAL", "In Renewal"
    RENEWED = "RENEWED", "Renewed"
    DECLINED = "DECLINED", "Declined"


class MouStatus(models.TextChoices):
    """Canonical MoU lifecycle states (DATA_DICTIONARY §6.4, M6-PO-01)."""

    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    EXPIRING_SOON = "EXPIRING_SOON", "Expiring Soon"
    EXPIRED = "EXPIRED", "Expired"
    RENEWED = "RENEWED", "Renewed"
    TERMINATED = "TERMINATED", "Terminated"


class InternshipSourceChannel(models.TextChoices):
    """Listing provenance enforcing INTERNAL_OFFICER in MVP (ADR-009, DD §6.6)."""

    INTERNAL_OFFICER = "INTERNAL_OFFICER", "Internal Officer"
    PARTNER_PORTAL = "PARTNER_PORTAL", "Partner Portal"


class InternshipOpportunityStatus(models.TextChoices):
    """Internship opening lifecycle states (DATA_DICTIONARY §6.6, M6-PO-02)."""

    OPEN = "OPEN", "Open"
    CLOSED = "CLOSED", "Closed"
    FILLED = "FILLED", "Filled"
    CANCELLED = "CANCELLED", "Cancelled"


class InternshipApplicationStatus(models.TextChoices):
    """Student internship nomination/application stages (DATA_DICTIONARY §6.7)."""

    APPLIED = "APPLIED", "Applied"
    SHORTLISTED = "SHORTLISTED", "Shortlisted"
    SELECTED = "SELECTED", "Selected"
    REJECTED = "REJECTED", "Rejected"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"


class StudentInternshipStatus(models.TextChoices):
    """Active & completed student internship execution states (DD §6.8)."""

    OFFERED = "OFFERED", "Offered"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    DROPPED = "DROPPED", "Dropped"


class IndustryVisitStatus(models.TextChoices):
    """Faculty industrial visit lifecycle states (DATA_DICTIONARY §6.9)."""

    PLANNED = "PLANNED", "Planned"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class SponsoredProjectStatus(models.TextChoices):
    """Industry sponsorship commercial lifecycle states (DD §6.10, M6-PO-05)."""

    PROPOSED = "PROPOSED", "Proposed"
    ACTIVE = "ACTIVE", "Active"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class ExpertSessionStatus(models.TextChoices):
    """Guest lecture & practitioner session states (DATA_DICTIONARY §6.11)."""

    SCHEDULED = "SCHEDULED", "Scheduled"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class CollaborationOutcomeType(models.TextChoices):
    """Institutional collaboration impact classifications (DATA_DICTIONARY §6.12)."""

    PROTOTYPE_DELIVERED = "PROTOTYPE_DELIVERED", "Prototype Delivered"
    JOINT_PATENT = "JOINT_PATENT", "Joint Patent"
    JOINT_PUBLICATION = "JOINT_PUBLICATION", "Joint Publication"
    CONSULTANCY = "CONSULTANCY", "Consultancy"
    LAB_SETUP = "LAB_SETUP", "Lab Setup"
    PLACEMENT_CONVERSION = "PLACEMENT_CONVERSION", "Placement Conversion"
    OTHER = "OTHER", "Other"


__all__ = [
    "BILLABLE_COMPANY_STATUSES",
    "CollaborationOutcomeType",
    "CompanyStatus",
    "ExpertSessionStatus",
    "IndustryVisitStatus",
    "InteractionType",
    "InternshipApplicationStatus",
    "InternshipOpportunityStatus",
    "InternshipSourceChannel",
    "MouRenewalStatus",
    "MouStatus",
    "SponsoredProjectStatus",
    "StudentInternshipStatus",
]
