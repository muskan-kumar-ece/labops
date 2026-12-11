"""Publication & ordered author domain services (M5.6-A / AC-RES-06)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import coerce_uuid
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
    PublicationType,
    VerificationStatus,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    Publication,
    PublicationAuthor,
    ResearchProject,
    StudentProfile,
)
from apps.researchops.services._outputs_common import (
    OUTPUT_UNSET,
    load_members_by_id,
    lock_parent_projects_in_order,
    run_output_resubmission,
    run_output_verification,
    validate_clean_text,
    validate_output_location_and_project,
    validate_strict_int,
)
from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    filter_publications_by_scope,
    get_publication_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_student_profile,
    require_writable_subscription,
)

PUBLICATION_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.publications.manage",
    "researchops.publications.verify",
)
PUBLICATION_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.publications.manage",
)
PUBLICATION_VERIFY_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.publications.verify",
)

PUBLICATION_AUDIT_ACTION_CREATED: Final[str] = "researchops.publication.created"
PUBLICATION_AUDIT_ACTION_UPDATED: Final[str] = "researchops.publication.updated"
PUBLICATION_AUDIT_ACTION_VERIFIED: Final[str] = "researchops.publication.verified"
PUBLICATION_AUDIT_ACTION_REJECTED: Final[str] = "researchops.publication.rejected"
PUBLICATION_AUDIT_ACTION_RESUBMITTED: Final[str] = "researchops.publication.resubmitted"

MAX_PUBLICATION_TITLE_LENGTH: Final[int] = 300
MAX_PUBLICATION_VENUE_LENGTH: Final[int] = 220
MAX_PUBLICATION_INDEXING_LENGTH: Final[int] = 80
MAX_PUBLICATION_DOI_LENGTH: Final[int] = 120
MAX_EXTERNAL_AUTHOR_NAME_LENGTH: Final[int] = 150
PUBLICATION_YEAR_MIN: Final[int] = 1900
PUBLICATION_YEAR_MAX: Final[int] = 2100
PUBLICATION_UNSET: Final[Any] = OUTPUT_UNSET

__all__ = [
    "MAX_EXTERNAL_AUTHOR_NAME_LENGTH",
    "MAX_PUBLICATION_DOI_LENGTH",
    "MAX_PUBLICATION_INDEXING_LENGTH",
    "MAX_PUBLICATION_TITLE_LENGTH",
    "MAX_PUBLICATION_VENUE_LENGTH",
    "PUBLICATION_AUDIT_ACTION_CREATED",
    "PUBLICATION_AUDIT_ACTION_REJECTED",
    "PUBLICATION_AUDIT_ACTION_RESUBMITTED",
    "PUBLICATION_AUDIT_ACTION_UPDATED",
    "PUBLICATION_AUDIT_ACTION_VERIFIED",
    "PUBLICATION_MANAGE_PERMISSIONS",
    "PUBLICATION_UNSET",
    "PUBLICATION_VERIFY_PERMISSIONS",
    "PUBLICATION_VIEW_PERMISSIONS",
    "PUBLICATION_YEAR_MAX",
    "PUBLICATION_YEAR_MIN",
    "PublicationAuthorDetail",
    "PublicationAuthorInput",
    "PublicationDetail",
    "create_publication",
    "enrich_publications",
    "get_publication",
    "list_publications",
    "list_publications_queryset",
    "resubmit_publication",
    "update_publication",
    "verify_publication",
]


@dataclass(frozen=True, slots=True)
class PublicationAuthorInput:
    """Validated input entry for ordered PublicationAuthor creation/replacement."""

    membership_id: uuid.UUID | None = None
    student_profile_id: uuid.UUID | None = None
    external_author_name: str = ""
    author_order: int = 1
    is_corresponding: bool = False


@dataclass(frozen=True, slots=True)
class PublicationAuthorDetail:
    """Enriched ordered author row minimizing student PII per GOV-024."""

    id: uuid.UUID
    publication_id: uuid.UUID
    author_type: str
    membership_id: uuid.UUID | None
    student_profile_id: uuid.UUID | None
    external_author_name: str
    author_order: int
    is_corresponding: bool
    display_name: str
    designation: str | None
    roll_number: str | None
    program: str | None


@dataclass(frozen=True, slots=True)
class PublicationDetail:
    """Enriched Publication read model joined with ordered authors & provenance."""

    id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    research_project_id: uuid.UUID | None
    title: str
    publication_type: str
    venue_name: str
    indexing: str
    doi: str
    publication_year: int
    published_date: date | None
    verification_status: str
    verified_by_membership_id: uuid.UUID | None
    verified_by_name: str
    verified_at: datetime | None
    created_by_membership_id: uuid.UUID
    created_by_name: str
    created_at: datetime
    updated_at: datetime
    authors: tuple[PublicationAuthorDetail, ...]


@dataclass(frozen=True, slots=True)
class _ValidatedAuthorSpec:
    membership_id: uuid.UUID | None
    student_profile_id: uuid.UUID | None
    external_author_name: str
    author_order: int
    is_corresponding: bool


def _peek_publication_project_id(
    tenant_id: uuid.UUID, publication_id: uuid.UUID
) -> uuid.UUID | None:
    return (
        Publication.objects.for_tenant(tenant_id)
        .filter(id=publication_id)
        .values_list("research_project_id", flat=True)
        .first()
    )


def _fetch_locked_publication(
    tenant_id: uuid.UUID,
    publication_id: uuid.UUID,
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> Publication:
    return get_publication_for_scope(
        tenant_id=tenant_id,
        publication_id=publication_id,
        scope=scope,
        action_label="Modifying this publication",
        lock_for_update=True,
        trusted_internal=trusted_internal,
    )


def _is_publication_self_verifier(
    tenant_id: uuid.UUID, publication: Publication, actor_membership_id: uuid.UUID
) -> bool:
    if publication.created_by_membership_id == actor_membership_id:
        return True
    return (
        PublicationAuthor.objects.for_tenant(tenant_id)
        .filter(
            publication_id=publication.id,
            membership_id=actor_membership_id,
        )
        .exists()
    )


def _assert_unique_doi(
    *,
    tenant_id: uuid.UUID,
    doi: str,
    exclude_publication_id: uuid.UUID | None = None,
) -> None:
    if not doi:
        return
    qs = Publication.objects.for_tenant(tenant_id).filter(doi__iexact=doi)
    if exclude_publication_id is not None:
        qs = qs.exclude(id=exclude_publication_id)
    if qs.exists():
        raise DuplicateResourceError(
            "A publication with this DOI already exists in this institution."
        )


def _validate_and_resolve_authors(
    *,
    tenant_id: uuid.UUID,
    authors: Sequence[PublicationAuthorInput],
) -> list[_ValidatedAuthorSpec]:
    """Validate ordered authors, 3-way XOR identity, PO-M56-04 & PO-M56-05 rules."""
    if not authors:
        raise ValidationDomainError(
            "At least one author is required when recording a publication."
        )

    seen_orders: set[int] = set()
    seen_members: set[uuid.UUID] = set()
    seen_students: set[uuid.UUID] = set()
    corresponding_count = 0
    resolved: list[_ValidatedAuthorSpec] = []

    for entry in authors:
        if not isinstance(entry.is_corresponding, bool):
            raise ValidationDomainError("is_corresponding must be a boolean.")
        order = validate_strict_int(
            entry.author_order, field_name="author_order", min_value=1
        )
        if order in seen_orders:
            raise ValidationDomainError(
                f"Duplicate author_order {order}; each author must have a unique order."
            )
        seen_orders.add(order)

        if entry.is_corresponding:
            corresponding_count += 1
            if corresponding_count > 1:
                raise ValidationDomainError(
                    "At most one author may be designated as the corresponding author."
                )

        ext_clean = validate_clean_text(
            entry.external_author_name,
            field_name="external_author_name",
            max_length=MAX_EXTERNAL_AUTHOR_NAME_LENGTH,
            required=False,
        )
        has_member = entry.membership_id is not None
        has_student = entry.student_profile_id is not None
        has_external = bool(ext_clean)
        if int(has_member) + int(has_student) + int(has_external) != 1:
            raise ValidationDomainError(
                "Each author must specify exactly one of membership_id, "
                "student_profile_id, or non-blank external_author_name."
            )

        member_uuid: uuid.UUID | None = None
        student_uuid: uuid.UUID | None = None
        if entry.membership_id is not None:
            member_uuid = coerce_uuid(entry.membership_id)
            if member_uuid in seen_members:
                raise ValidationDomainError(
                    "Duplicate internal staff membership_id in publication authors."
                )
            seen_members.add(member_uuid)
            require_active_membership(
                tenant_id=tenant_id,
                membership_id=member_uuid,
                field_label="Publication author membership",
            )
        elif entry.student_profile_id is not None:
            student_uuid = coerce_uuid(entry.student_profile_id)
            if student_uuid in seen_students:
                raise ValidationDomainError(
                    "Duplicate student_profile_id in publication authors."
                )
            seen_students.add(student_uuid)
            require_student_profile(
                tenant_id=tenant_id,
                student_profile_id=student_uuid,
                allowed_statuses=ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
            )

        resolved.append(
            _ValidatedAuthorSpec(
                membership_id=member_uuid,
                student_profile_id=student_uuid,
                external_author_name=ext_clean,
                author_order=order,
                is_corresponding=entry.is_corresponding,
            )
        )

    return resolved


def _author_audit_snapshot(
    specs: Sequence[_ValidatedAuthorSpec],
) -> list[dict[str, Any]]:
    return [
        {
            "author_order": s.author_order,
            "membership_id": str(s.membership_id) if s.membership_id else None,
            "student_profile_id": (
                str(s.student_profile_id) if s.student_profile_id else None
            ),
            "external_author_name": s.external_author_name,
            "is_corresponding": s.is_corresponding,
        }
        for s in sorted(specs, key=lambda item: item.author_order)
    ]


def _revalidate_publication_for_resubmit(
    tenant_id: uuid.UUID,
    publication: Publication,
    locked_projects: dict[uuid.UUID, ResearchProject],
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> None:
    """Re-verify location, linked project, DOI & author eligibility on resubmit."""
    validate_output_location_and_project(
        tenant_id=tenant_id,
        campus_id=publication.campus_id,
        department_id=publication.department_id,
        research_project_id=publication.research_project_id,
        locked_projects=locked_projects,
        scope=scope,
        action_label="Resubmitting this publication",
        trusted_internal=trusted_internal,
    )
    _assert_unique_doi(
        tenant_id=tenant_id,
        doi=publication.doi,
        exclude_publication_id=publication.id,
    )
    existing_authors = list(
        PublicationAuthor.objects.for_tenant(tenant_id)
        .filter(publication_id=publication.id)
        .order_by("author_order", "id")
    )
    _validate_and_resolve_authors(
        tenant_id=tenant_id,
        authors=[
            PublicationAuthorInput(
                membership_id=row.membership_id,
                student_profile_id=row.student_profile_id,
                external_author_name=row.external_author_name,
                author_order=row.author_order,
                is_corresponding=row.is_corresponding,
            )
            for row in existing_authors
        ],
    )


def create_publication(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    title: str,
    publication_type: str,
    venue_name: str,
    publication_year: int,
    authors: Sequence[PublicationAuthorInput],
    research_project_id: uuid.UUID | None = None,
    indexing: str = "",
    doi: str = "",
    published_date: date | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Publication:
    """Create a SUBMITTED institutional publication with ordered authors atomically."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PUBLICATION_MANAGE_PERMISSIONS,
        detail=(
            "Recording publications requires researchops.publications.manage "
            "permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    clean_campus_id = coerce_uuid(campus_id)
    clean_department_id = coerce_uuid(department_id)
    clean_project_id = (
        coerce_uuid(research_project_id) if research_project_id is not None else None
    )
    clean_title = validate_clean_text(
        title, field_name="title", max_length=MAX_PUBLICATION_TITLE_LENGTH
    )
    clean_venue = validate_clean_text(
        venue_name, field_name="venue_name", max_length=MAX_PUBLICATION_VENUE_LENGTH
    )
    clean_indexing = validate_clean_text(
        indexing,
        field_name="indexing",
        max_length=MAX_PUBLICATION_INDEXING_LENGTH,
        required=False,
    )
    clean_doi = validate_clean_text(
        doi, field_name="doi", max_length=MAX_PUBLICATION_DOI_LENGTH, required=False
    )
    clean_type = (publication_type or "").strip()
    if clean_type not in PublicationType.values:
        raise ValidationDomainError(
            f"Unsupported publication_type '{publication_type}'."
        )
    clean_year = validate_strict_int(
        publication_year,
        field_name="publication_year",
        min_value=PUBLICATION_YEAR_MIN,
        max_value=PUBLICATION_YEAR_MAX,
    )
    if published_date is not None and not isinstance(published_date, date):
        raise ValidationDomainError("published_date must be a valid calendar date.")

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[clean_project_id],
            scope=scope,
            action_label="Linking publication to this research project",
            trusted_internal=trusted_internal,
        )
        validate_output_location_and_project(
            tenant_id=validated_tenant,
            campus_id=clean_campus_id,
            department_id=clean_department_id,
            research_project_id=clean_project_id,
            locked_projects=locked_projects,
            scope=scope,
            action_label="Recording publication in this institutional unit",
            trusted_internal=trusted_internal,
        )
        _assert_unique_doi(tenant_id=validated_tenant, doi=clean_doi)
        author_specs = _validate_and_resolve_authors(
            tenant_id=validated_tenant, authors=authors
        )

        pub = Publication(
            tenant_id=validated_tenant,
            campus_id=clean_campus_id,
            department_id=clean_department_id,
            research_project_id=clean_project_id,
            title=clean_title,
            publication_type=clean_type,
            venue_name=clean_venue,
            indexing=clean_indexing,
            doi=clean_doi,
            publication_year=clean_year,
            published_date=published_date,
            verification_status=VerificationStatus.SUBMITTED,
            verified_by_membership_id=None,
            verified_at=None,
            created_by_membership_id=actor.id,
        )
        pub.clean_fields()
        pub.clean()
        try:
            with transaction.atomic():
                pub.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A publication with this DOI already exists in this institution."
            ) from exc

        author_rows = [
            PublicationAuthor(
                tenant_id=validated_tenant,
                publication_id=pub.id,
                membership_id=spec.membership_id,
                student_profile_id=spec.student_profile_id,
                external_author_name=spec.external_author_name,
                author_order=spec.author_order,
                is_corresponding=spec.is_corresponding,
            )
            for spec in author_specs
        ]
        try:
            with transaction.atomic():
                PublicationAuthor.objects.bulk_create(author_rows)
        except IntegrityError as exc:
            raise ValidationDomainError(
                "Publication author ordering or attribution violated uniqueness rules."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=PUBLICATION_AUDIT_ACTION_CREATED,
            resource_type="publication",
            resource_id=pub.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "campus_id": str(pub.campus_id),
                "department_id": str(pub.department_id),
                "research_project_id": (
                    str(pub.research_project_id) if pub.research_project_id else None
                ),
                "title": pub.title,
                "publication_type": pub.publication_type,
                "venue_name": pub.venue_name,
                "indexing": pub.indexing,
                "doi": pub.doi,
                "publication_year": pub.publication_year,
                "published_date": (
                    pub.published_date.isoformat() if pub.published_date else None
                ),
                "verification_status": pub.verification_status,
                "authors": _author_audit_snapshot(author_specs),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return pub


def update_publication(
    *,
    tenant_id: uuid.UUID,
    publication_id: uuid.UUID,
    campus_id: uuid.UUID | Any = OUTPUT_UNSET,
    department_id: uuid.UUID | Any = OUTPUT_UNSET,
    research_project_id: uuid.UUID | None | Any = OUTPUT_UNSET,
    title: str | Any = OUTPUT_UNSET,
    publication_type: str | Any = OUTPUT_UNSET,
    venue_name: str | Any = OUTPUT_UNSET,
    indexing: str | Any = OUTPUT_UNSET,
    doi: str | Any = OUTPUT_UNSET,
    publication_year: int | Any = OUTPUT_UNSET,
    published_date: date | None | Any = OUTPUT_UNSET,
    authors: Sequence[PublicationAuthorInput] | Any = OUTPUT_UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Publication:
    """Update SUBMITTED or REJECTED publication metadata/authors atomically."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PUBLICATION_MANAGE_PERMISSIONS,
        detail=(
            "Updating publications requires researchops.publications.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    pub_uuid = coerce_uuid(publication_id)
    requested_project_id: uuid.UUID | None = (
        coerce_uuid(research_project_id)
        if research_project_id is not OUTPUT_UNSET and research_project_id is not None
        else None
    )

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        hinted_project_id = _peek_publication_project_id(validated_tenant, pub_uuid)
        locked_projects = lock_parent_projects_in_order(
            tenant_id=validated_tenant,
            project_ids=[hinted_project_id, requested_project_id],
            scope=scope,
            action_label="Updating this publication",
            trusted_internal=trusted_internal,
        )
        pub = _fetch_locked_publication(
            validated_tenant, pub_uuid, scope, trusted_internal
        )
        if (
            pub.research_project_id is not None
            and pub.research_project_id not in locked_projects
        ):
            locked_projects[pub.research_project_id] = lock_parent_projects_in_order(
                tenant_id=validated_tenant,
                project_ids=[pub.research_project_id],
                scope=scope,
                action_label="Updating this publication",
                trusted_internal=trusted_internal,
            )[pub.research_project_id]

        assert_expected_updated_at(
            actual=pub.updated_at,
            expected=expected_updated_at,
            resource_label="Publication",
        )
        if pub.verification_status == VerificationStatus.VERIFIED:
            raise InvalidStateTransitionError(
                "Verified publications are locked and cannot be edited."
            )

        changes: dict[str, Any] = {}
        new_campus_id = (
            coerce_uuid(campus_id) if campus_id is not OUTPUT_UNSET else pub.campus_id
        )
        new_department_id = (
            coerce_uuid(department_id)
            if department_id is not OUTPUT_UNSET
            else pub.department_id
        )
        if research_project_id is OUTPUT_UNSET:
            new_project_id = pub.research_project_id
        elif research_project_id is None:
            new_project_id = None
        else:
            new_project_id = coerce_uuid(research_project_id)

        if (
            new_campus_id != pub.campus_id
            or new_department_id != pub.department_id
            or (
                research_project_id is not OUTPUT_UNSET
                and new_project_id != pub.research_project_id
            )
        ):
            validate_output_location_and_project(
                tenant_id=validated_tenant,
                campus_id=new_campus_id,
                department_id=new_department_id,
                research_project_id=new_project_id,
                locked_projects=locked_projects,
                scope=scope,
                action_label="Updating publication institutional unit or project",
                trusted_internal=trusted_internal,
            )
            if new_campus_id != pub.campus_id:
                changes["campus_id"] = {
                    "before": str(pub.campus_id),
                    "after": str(new_campus_id),
                }
                pub.campus_id = new_campus_id
            if new_department_id != pub.department_id:
                changes["department_id"] = {
                    "before": str(pub.department_id),
                    "after": str(new_department_id),
                }
                pub.department_id = new_department_id
            if (
                research_project_id is not OUTPUT_UNSET
                and new_project_id != pub.research_project_id
            ):
                changes["research_project_id"] = {
                    "before": (
                        str(pub.research_project_id)
                        if pub.research_project_id
                        else None
                    ),
                    "after": str(new_project_id) if new_project_id else None,
                }
                pub.research_project_id = new_project_id

        if title is not OUTPUT_UNSET:
            clean_title = validate_clean_text(
                title, field_name="title", max_length=MAX_PUBLICATION_TITLE_LENGTH
            )
            if clean_title != pub.title:
                changes["title"] = {"before": pub.title, "after": clean_title}
                pub.title = clean_title

        if publication_type is not OUTPUT_UNSET:
            clean_type = (publication_type or "").strip()
            if clean_type not in PublicationType.values:
                raise ValidationDomainError(
                    f"Unsupported publication_type '{publication_type}'."
                )
            if clean_type != pub.publication_type:
                changes["publication_type"] = {
                    "before": pub.publication_type,
                    "after": clean_type,
                }
                pub.publication_type = clean_type

        if venue_name is not OUTPUT_UNSET:
            clean_venue = validate_clean_text(
                venue_name,
                field_name="venue_name",
                max_length=MAX_PUBLICATION_VENUE_LENGTH,
            )
            if clean_venue != pub.venue_name:
                changes["venue_name"] = {"before": pub.venue_name, "after": clean_venue}
                pub.venue_name = clean_venue

        if indexing is not OUTPUT_UNSET:
            clean_indexing = validate_clean_text(
                indexing,
                field_name="indexing",
                max_length=MAX_PUBLICATION_INDEXING_LENGTH,
                required=False,
            )
            if clean_indexing != pub.indexing:
                changes["indexing"] = {"before": pub.indexing, "after": clean_indexing}
                pub.indexing = clean_indexing

        if doi is not OUTPUT_UNSET:
            clean_doi = validate_clean_text(
                doi,
                field_name="doi",
                max_length=MAX_PUBLICATION_DOI_LENGTH,
                required=False,
            )
            _assert_unique_doi(
                tenant_id=validated_tenant,
                doi=clean_doi,
                exclude_publication_id=pub.id,
            )
            if clean_doi != pub.doi:
                changes["doi"] = {"before": pub.doi, "after": clean_doi}
                pub.doi = clean_doi

        if publication_year is not OUTPUT_UNSET:
            clean_year = validate_strict_int(
                publication_year,
                field_name="publication_year",
                min_value=PUBLICATION_YEAR_MIN,
                max_value=PUBLICATION_YEAR_MAX,
            )
            if clean_year != pub.publication_year:
                changes["publication_year"] = {
                    "before": pub.publication_year,
                    "after": clean_year,
                }
                pub.publication_year = clean_year

        if published_date is not OUTPUT_UNSET:
            if published_date is not None and not isinstance(published_date, date):
                raise ValidationDomainError(
                    "published_date must be a valid calendar date."
                )
            if published_date != pub.published_date:
                changes["published_date"] = {
                    "before": (
                        pub.published_date.isoformat() if pub.published_date else None
                    ),
                    "after": published_date.isoformat() if published_date else None,
                }
                pub.published_date = published_date

        replaced_authors: list[_ValidatedAuthorSpec] | None = None
        if authors is not OUTPUT_UNSET:
            replaced_authors = _validate_and_resolve_authors(
                tenant_id=validated_tenant, authors=authors
            )
            changes["authors"] = _author_audit_snapshot(replaced_authors)

        if not changes:
            raise ValidationDomainError(
                "Provide at least one publication field or authors list to update."
            )

        pub.clean_fields()
        pub.clean()
        try:
            with transaction.atomic():
                pub.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A publication with this DOI already exists in this institution."
            ) from exc

        if replaced_authors is not None:
            PublicationAuthor.objects.for_tenant(validated_tenant).filter(
                publication_id=pub.id
            ).delete()
            try:
                with transaction.atomic():
                    PublicationAuthor.objects.bulk_create(
                        [
                            PublicationAuthor(
                                tenant_id=validated_tenant,
                                publication_id=pub.id,
                                membership_id=spec.membership_id,
                                student_profile_id=spec.student_profile_id,
                                external_author_name=spec.external_author_name,
                                author_order=spec.author_order,
                                is_corresponding=spec.is_corresponding,
                            )
                            for spec in replaced_authors
                        ]
                    )
            except IntegrityError as exc:
                raise ValidationDomainError(
                    "Publication author ordering or attribution violated "
                    "uniqueness rules."
                ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=PUBLICATION_AUDIT_ACTION_UPDATED,
            resource_type="publication",
            resource_id=pub.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return pub


def verify_publication(
    *,
    tenant_id: uuid.UUID,
    publication_id: uuid.UUID,
    decision: str,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Publication:
    """Verify or reject a SUBMITTED publication; blocks creator & internal authors."""
    return cast(
        Publication,
        run_output_verification(
            tenant_id=tenant_id,
            record_id=publication_id,
            decision=decision,
            remarks=remarks,
            expected_updated_at=expected_updated_at,
            scope=scope,
            caller_permissions=caller_permissions,
            verify_permissions=PUBLICATION_VERIFY_PERMISSIONS,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            resource_type="publication",
            action_verified=PUBLICATION_AUDIT_ACTION_VERIFIED,
            action_rejected=PUBLICATION_AUDIT_ACTION_REJECTED,
            peek_project_id_fn=_peek_publication_project_id,
            fetch_locked_fn=_fetch_locked_publication,
            is_self_verifier_fn=_is_publication_self_verifier,
            entity_label="publication",
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            trusted_internal=trusted_internal,
        ),
    )


def resubmit_publication(
    *,
    tenant_id: uuid.UUID,
    publication_id: uuid.UUID,
    remarks: str = "",
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Publication:
    """Transition a REJECTED publication back to SUBMITTED for verification review."""
    return cast(
        Publication,
        run_output_resubmission(
            tenant_id=tenant_id,
            record_id=publication_id,
            remarks=remarks,
            expected_updated_at=expected_updated_at,
            scope=scope,
            caller_permissions=caller_permissions,
            manage_permissions=PUBLICATION_MANAGE_PERMISSIONS,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            resource_type="publication",
            action_resubmitted=PUBLICATION_AUDIT_ACTION_RESUBMITTED,
            peek_project_id_fn=_peek_publication_project_id,
            fetch_locked_fn=_fetch_locked_publication,
            revalidate_fn=_revalidate_publication_for_resubmit,
            entity_label="publication",
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
            trusted_internal=trusted_internal,
        ),
    )


def get_publication(
    *,
    tenant_id: uuid.UUID,
    publication_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> Publication:
    """Retrieve a single scoped Publication after verifying view permissions."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PUBLICATION_VIEW_PERMISSIONS,
        detail=(
            "Viewing publications requires researchops.projects.view, "
            "researchops.publications.manage, or researchops.publications.verify "
            "permission."
        ),
        trusted_internal=trusted_internal,
    )
    return get_publication_for_scope(
        tenant_id=validated_tenant,
        publication_id=coerce_uuid(publication_id),
        scope=scope,
        action_label="Viewing this publication",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )


def list_publications_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    publication_type: str | None = None,
    verification_status: str | None = None,
    publication_year: int | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[Publication]:
    """Return scoped Publication queryset with validated optional filter parameters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PUBLICATION_VIEW_PERMISSIONS,
        detail=(
            "Listing publications requires researchops.projects.view, "
            "researchops.publications.manage, or researchops.publications.verify "
            "permission."
        ),
        trusted_internal=trusted_internal,
    )
    qs = filter_publications_by_scope(
        tenant_id=validated_tenant,
        queryset=Publication.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if research_project_id is not None:
        qs = qs.filter(research_project_id=coerce_uuid(research_project_id))
    if publication_type is not None:
        clean_type = publication_type.strip()
        if clean_type not in PublicationType.values:
            raise ValidationDomainError(
                f"Invalid publication_type filter '{publication_type}'."
            )
        qs = qs.filter(publication_type=clean_type)
    if verification_status is not None:
        clean_ver = verification_status.strip()
        if clean_ver not in VerificationStatus.values:
            raise ValidationDomainError(
                f"Invalid verification_status filter '{verification_status}'."
            )
        qs = qs.filter(verification_status=clean_ver)
    if publication_year is not None:
        clean_yr = validate_strict_int(
            publication_year,
            field_name="publication_year",
            min_value=PUBLICATION_YEAR_MIN,
            max_value=PUBLICATION_YEAR_MAX,
        )
        qs = qs.filter(publication_year=clean_yr)
    if search:
        clean_search = search.strip()
        if clean_search:
            qs = qs.filter(
                Q(title__icontains=clean_search)
                | Q(venue_name__icontains=clean_search)
                | Q(doi__icontains=clean_search)
            )
    return qs.order_by("-publication_year", "-created_at", "id")


def enrich_publications(
    *, tenant_id: uuid.UUID, rows: Sequence[Publication]
) -> list[PublicationDetail]:
    """Batch-enrich Publications with ordered authors and provenance names."""
    validated_tenant = require_matching_tenant(tenant_id)
    row_list = list(rows)
    if not row_list:
        return []

    pub_ids = [row.id for row in row_list]
    author_rows = list(
        PublicationAuthor.objects.for_tenant(validated_tenant)
        .filter(publication_id__in=pub_ids)
        .order_by("publication_id", "author_order", "id")
    )
    member_ids: list[uuid.UUID | None] = []
    for row in row_list:
        member_ids.append(row.created_by_membership_id)
        member_ids.append(row.verified_by_membership_id)
    for author in author_rows:
        member_ids.append(author.membership_id)

    members_by_id = load_members_by_id(
        tenant_id=validated_tenant, membership_ids=member_ids
    )
    faculty_desig_by_member: dict[uuid.UUID, str] = {}
    staff_author_member_ids = sorted(
        {a.membership_id for a in author_rows if a.membership_id is not None}, key=str
    )
    if staff_author_member_ids:
        faculty_desig_by_member = {
            row["membership_id"]: str(row["designation"] or "")
            for row in FacultyProfile.objects.for_tenant(validated_tenant)
            .filter(membership_id__in=staff_author_member_ids)
            .values("membership_id", "designation")
        }

    student_ids = sorted(
        {a.student_profile_id for a in author_rows if a.student_profile_id is not None},
        key=str,
    )
    students_by_id = (
        {
            s.id: s
            for s in StudentProfile.objects.for_tenant(validated_tenant)
            .filter(id__in=student_ids)
            .only("id", "roll_number", "full_name", "program")
        }
        if student_ids
        else {}
    )

    authors_by_pub: dict[uuid.UUID, list[PublicationAuthorDetail]] = {}
    for author in author_rows:
        if author.membership_id is not None:
            member = members_by_id.get(author.membership_id)
            user = getattr(member, "user", None) if member is not None else None
            display_name = str(getattr(user, "full_name", "") or "")
            designation = faculty_desig_by_member.get(
                author.membership_id,
                str(getattr(member, "designation", "") or "") if member else "",
            )
            detail = PublicationAuthorDetail(
                id=author.id,
                publication_id=author.publication_id,
                author_type="STAFF",
                membership_id=author.membership_id,
                student_profile_id=None,
                external_author_name="",
                author_order=author.author_order,
                is_corresponding=author.is_corresponding,
                display_name=display_name,
                designation=designation,
                roll_number=None,
                program=None,
            )
        elif author.student_profile_id is not None:
            student = students_by_id.get(author.student_profile_id)
            detail = PublicationAuthorDetail(
                id=author.id,
                publication_id=author.publication_id,
                author_type="STUDENT",
                membership_id=None,
                student_profile_id=author.student_profile_id,
                external_author_name="",
                author_order=author.author_order,
                is_corresponding=author.is_corresponding,
                display_name=student.full_name if student is not None else "",
                designation=None,
                roll_number=student.roll_number if student is not None else "",
                program=student.program if student is not None else "",
            )
        else:
            detail = PublicationAuthorDetail(
                id=author.id,
                publication_id=author.publication_id,
                author_type="EXTERNAL",
                membership_id=None,
                student_profile_id=None,
                external_author_name=author.external_author_name,
                author_order=author.author_order,
                is_corresponding=author.is_corresponding,
                display_name=author.external_author_name,
                designation=None,
                roll_number=None,
                program=None,
            )
        authors_by_pub.setdefault(author.publication_id, []).append(detail)

    enriched: list[PublicationDetail] = []
    for row in row_list:
        creator = members_by_id.get(row.created_by_membership_id)
        creator_user = getattr(creator, "user", None) if creator is not None else None
        verifier = (
            members_by_id.get(row.verified_by_membership_id)
            if row.verified_by_membership_id is not None
            else None
        )
        verifier_user = (
            getattr(verifier, "user", None) if verifier is not None else None
        )
        enriched.append(
            PublicationDetail(
                id=row.id,
                campus_id=row.campus_id,
                department_id=row.department_id,
                research_project_id=row.research_project_id,
                title=row.title,
                publication_type=row.publication_type,
                venue_name=row.venue_name,
                indexing=row.indexing,
                doi=row.doi,
                publication_year=row.publication_year,
                published_date=row.published_date,
                verification_status=row.verification_status,
                verified_by_membership_id=row.verified_by_membership_id,
                verified_by_name=str(getattr(verifier_user, "full_name", "") or ""),
                verified_at=row.verified_at,
                created_by_membership_id=row.created_by_membership_id,
                created_by_name=str(getattr(creator_user, "full_name", "") or ""),
                created_at=row.created_at,
                updated_at=row.updated_at,
                authors=tuple(authors_by_pub.get(row.id, ())),
            )
        )
    return enriched


def list_publications(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    publication_type: str | None = None,
    verification_status: str | None = None,
    publication_year: int | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> list[PublicationDetail]:
    """List and enrich scoped Publications matching optional filter criteria."""
    rows = list(
        list_publications_queryset(
            tenant_id=tenant_id,
            scope=scope,
            caller_permissions=caller_permissions,
            campus_id=campus_id,
            department_id=department_id,
            research_project_id=research_project_id,
            publication_type=publication_type,
            verification_status=verification_status,
            publication_year=publication_year,
            search=search,
            trusted_internal=trusted_internal,
        )
    )
    return enrich_publications(tenant_id=tenant_id, rows=rows)
