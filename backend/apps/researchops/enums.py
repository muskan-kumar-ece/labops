"""Canonical ResearchOps enumerations and state graphs (DATA_DICTIONARY.md §5)."""

from __future__ import annotations

from django.db import models


class StudentProfileStatus(models.TextChoices):
    """Institution-managed student enrollment statuses (DD §5.2, ADR-003)."""

    ACTIVE = "ACTIVE", "Active"
    GRADUATED = "GRADUATED", "Graduated"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    ALUMNI = "ALUMNI", "Alumni"


ELIGIBLE_PUBLICATION_STUDENT_STATUSES: frozenset[str] = frozenset(
    {
        StudentProfileStatus.ACTIVE,
        StudentProfileStatus.GRADUATED,
        StudentProfileStatus.ALUMNI,
    }
)


class ResearchProjectType(models.TextChoices):
    """Unified ResearchOps project categories (ADR-008 / DATA_DICTIONARY §5.3)."""

    FACULTY_RESEARCH = "FACULTY_RESEARCH", "Faculty Research"
    STUDENT_PROJECT = "STUDENT_PROJECT", "Student Project"
    INNOVATION = "INNOVATION", "Innovation"


class ResearchProjectStatus(models.TextChoices):
    """Canonical lifecycle states for research_projects (DATA_DICTIONARY §5.3)."""

    DRAFT = "DRAFT", "Draft"
    PROPOSED = "PROPOSED", "Proposed"
    UNDER_REVIEW = "UNDER_REVIEW", "Under Review"
    APPROVED = "APPROVED", "Approved"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    ON_HOLD = "ON_HOLD", "On Hold"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"
    REJECTED = "REJECTED", "Rejected"


ACTIVE_RESEARCH_PROJECT_STATUSES: frozenset[str] = frozenset(
    {
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
    }
)

# ANALYTICS_REPORTING_SPECIFICATION §4.3 & GOV-004: non-draft portfolio projects
# exclude DRAFT, CANCELLED, and REJECTED across faculty/student quota usage.
NON_QUOTA_CONSUMING_PROJECT_STATUSES: frozenset[str] = frozenset(
    {
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    }
)

ALLOWED_PROJECT_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    ResearchProjectStatus.DRAFT: frozenset(
        {
            ResearchProjectStatus.PROPOSED,
            ResearchProjectStatus.IN_PROGRESS,
        }
    ),
    ResearchProjectStatus.PROPOSED: frozenset(
        {
            ResearchProjectStatus.UNDER_REVIEW,
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.REJECTED,
        }
    ),
    ResearchProjectStatus.UNDER_REVIEW: frozenset(
        {
            ResearchProjectStatus.DRAFT,
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.REJECTED,
        }
    ),
    ResearchProjectStatus.APPROVED: frozenset({ResearchProjectStatus.IN_PROGRESS}),
    ResearchProjectStatus.IN_PROGRESS: frozenset(
        {
            ResearchProjectStatus.ON_HOLD,
            ResearchProjectStatus.COMPLETED,
            ResearchProjectStatus.CANCELLED,
        }
    ),
    ResearchProjectStatus.ON_HOLD: frozenset(
        {
            ResearchProjectStatus.IN_PROGRESS,
            ResearchProjectStatus.COMPLETED,
            ResearchProjectStatus.CANCELLED,
        }
    ),
    ResearchProjectStatus.COMPLETED: frozenset(),
    ResearchProjectStatus.CANCELLED: frozenset(),
    ResearchProjectStatus.REJECTED: frozenset(),
}

REVIEW_REQUIRED_PROJECT_TARGET_STATUSES: frozenset[str] = frozenset(
    {
        ResearchProjectStatus.UNDER_REVIEW,
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.REJECTED,
    }
)


class ProjectMemberRole(models.TextChoices):
    """Canonical project team participant roles (DATA_DICTIONARY §5.4)."""

    PI = "PI", "Principal Investigator"
    CO_PI = "CO_PI", "Co-Principal Investigator"
    STUDENT_LEAD = "STUDENT_LEAD", "Student Lead"
    TEAM_MEMBER = "TEAM_MEMBER", "Team Member"
    MENTOR = "MENTOR", "Mentor"


class GuideRole(models.TextChoices):
    """Faculty guide / supervisor allocation roles (DATA_DICTIONARY §5.5)."""

    PRIMARY_GUIDE = "PRIMARY_GUIDE", "Primary Guide"
    CO_GUIDE = "CO_GUIDE", "Co-Guide"


class ResearchMilestoneStatus(models.TextChoices):
    """Canonical P0 milestone states (DD §5.6; PSC-03 deferred to P1)."""

    PENDING = "PENDING", "Pending"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    OVERDUE = "OVERDUE", "Overdue"
    CANCELLED = "CANCELLED", "Cancelled"


MILESTONE_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        ResearchMilestoneStatus.COMPLETED,
        ResearchMilestoneStatus.CANCELLED,
    }
)

MILESTONE_OPEN_DEADLINE_STATUSES: frozenset[str] = frozenset(
    {
        ResearchMilestoneStatus.PENDING,
        ResearchMilestoneStatus.IN_PROGRESS,
    }
)

ALLOWED_MILESTONE_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    ResearchMilestoneStatus.PENDING: frozenset(
        {
            ResearchMilestoneStatus.IN_PROGRESS,
            ResearchMilestoneStatus.COMPLETED,
            ResearchMilestoneStatus.OVERDUE,
            ResearchMilestoneStatus.CANCELLED,
        }
    ),
    ResearchMilestoneStatus.IN_PROGRESS: frozenset(
        {
            ResearchMilestoneStatus.COMPLETED,
            ResearchMilestoneStatus.OVERDUE,
            ResearchMilestoneStatus.CANCELLED,
        }
    ),
    ResearchMilestoneStatus.OVERDUE: frozenset(
        {
            ResearchMilestoneStatus.COMPLETED,
            ResearchMilestoneStatus.CANCELLED,
        }
    ),
    ResearchMilestoneStatus.COMPLETED: frozenset(),
    ResearchMilestoneStatus.CANCELLED: frozenset(),
}


class FundingSourceType(models.TextChoices):
    """Sponsor classification values for research_funding (DD §5.8)."""

    INTERNAL_INSTITUTION = "INTERNAL_INSTITUTION", "Internal Institution"
    GOVERNMENT_GRANT = "GOVERNMENT_GRANT", "Government Grant"
    INDUSTRY_SPONSORSHIP = "INDUSTRY_SPONSORSHIP", "Industry Sponsorship"
    OTHER_EXTERNAL = "OTHER_EXTERNAL", "Other External"


class ResearchFundingStatus(models.TextChoices):
    """Grant lifecycle statuses for research_funding (DD §5.8)."""

    PROPOSED = "PROPOSED", "Proposed"
    SANCTIONED = "SANCTIONED", "Sanctioned"
    ACTIVE = "ACTIVE", "Active"
    EXHAUSTED = "EXHAUSTED", "Exhausted"
    CLOSED = "CLOSED", "Closed"


class FundingTransactionType(models.TextChoices):
    """Append-only grant ledger movement types (DD §5.9)."""

    DISBURSEMENT = "DISBURSEMENT", "Disbursement"
    EXPENDITURE = "EXPENDITURE", "Expenditure"
    REFUND = "REFUND", "Refund"


class PublicationType(models.TextChoices):
    """Academic publication categories for publications (DD §5.10)."""

    JOURNAL = "JOURNAL", "Journal Article"
    CONFERENCE = "CONFERENCE", "Conference Paper"
    BOOK_CHAPTER = "BOOK_CHAPTER", "Book Chapter"
    BOOK = "BOOK", "Book"
    PREPRINT = "PREPRINT", "Preprint"


class VerificationStatus(models.TextChoices):
    """Institutional verification states for publications and patents."""

    SUBMITTED = "SUBMITTED", "Submitted"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


class VerificationDecision(models.TextChoices):
    """Coordinator verification decisions allowed on SUBMITTED records."""

    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


VERIFICATION_DECISION_TARGET_STATUSES: frozenset[str] = frozenset(
    VerificationDecision.values
)


class PatentStatus(models.TextChoices):
    """Patent prosecution stage values (DD §5.12)."""

    FILED = "FILED", "Filed"
    PUBLISHED = "PUBLISHED", "Published"
    EXAMINATION = "EXAMINATION", "Examination"
    GRANTED = "GRANTED", "Granted"
    ABANDONED = "ABANDONED", "Abandoned"
    REJECTED = "REJECTED", "Rejected"


class IncubationStage(models.TextChoices):
    """Innovation incubation lifecycle stages (DD §5.13)."""

    IDEATION = "IDEATION", "Ideation"
    PROTOTYPING = "PROTOTYPING", "Prototyping"
    INCUBATED = "INCUBATED", "Incubated"
    COMMERCIALIZED = "COMMERCIALIZED", "Commercialized"


class PrototypeStatus(models.TextChoices):
    """Prototype iteration statuses (DD §5.14; PSC-05 deferred to P1)."""

    IN_BUILD = "IN_BUILD", "In Build"
    TESTED = "TESTED", "Tested"
    DEMONSTRATED = "DEMONSTRATED", "Demonstrated"


class ProjectDocumentType(models.TextChoices):
    """Classification of project file attachments (DD §5.15)."""

    PROPOSAL = "PROPOSAL", "Proposal"
    REPORT = "REPORT", "Report"
    ETHICS = "ETHICS", "Ethics Clearance"
    DELIVERABLE = "DELIVERABLE", "Deliverable"
    OTHER = "OTHER", "Other"
