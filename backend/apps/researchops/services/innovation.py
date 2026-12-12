"""Innovation TRL & prototype record domain services (M5.6-C & M5.6-D)."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import transaction
from django.db.models import QuerySet

from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    IncubationStage,
    PrototypeStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import (
    InnovationProject,
    PrototypeRecord,
    ResearchProject,
)
from apps.researchops.services._outputs_common import (
    OUTPUT_UNSET,
    TERMINAL_LINKED_PROJECT_STATUSES,
    validate_clean_text,
    validate_strict_int,
)
from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    get_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)
from apps.researchops.services.documents import (
    PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
    PROTOTYPE_PHOTO_RESOURCE_TYPES,
    validate_researchops_file_for_linking,
)

INNOVATION_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.innovation.manage",
)
INNOVATION_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.innovation.manage",
)

INNOVATION_AUDIT_ACTION_UPDATED: Final[str] = "researchops.innovation.updated"
PROTOTYPE_AUDIT_ACTION_CREATED: Final[str] = "researchops.prototype.created"
PROTOTYPE_AUDIT_ACTION_UPDATED: Final[str] = "researchops.prototype.updated"

INNOVATION_TRL_MIN: Final[int] = 1
INNOVATION_TRL_MAX: Final[int] = 9
MAX_INNOVATION_TARGET_SECTOR_LENGTH: Final[int] = 100
MAX_PROTOTYPE_NAME_LENGTH: Final[int] = 160
MAX_PROTOTYPE_VERSION_LABEL_LENGTH: Final[int] = 32
INNOVATION_UNSET: Final[Any] = OUTPUT_UNSET

__all__ = [
    "INNOVATION_AUDIT_ACTION_UPDATED",
    "INNOVATION_MANAGE_PERMISSIONS",
    "INNOVATION_TRL_MAX",
    "INNOVATION_TRL_MIN",
    "INNOVATION_UNSET",
    "INNOVATION_VIEW_PERMISSIONS",
    "MAX_INNOVATION_TARGET_SECTOR_LENGTH",
    "MAX_PROTOTYPE_NAME_LENGTH",
    "MAX_PROTOTYPE_VERSION_LABEL_LENGTH",
    "PROTOTYPE_AUDIT_ACTION_CREATED",
    "PROTOTYPE_AUDIT_ACTION_UPDATED",
    "create_prototype_record",
    "get_innovation_project",
    "get_prototype_record",
    "list_prototype_records",
    "list_prototype_records_queryset",
    "update_innovation_project",
    "update_prototype_record",
]


def _require_innovation_project_parent(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str,
    lock_for_update: bool,
    trusted_internal: bool,
    reject_terminal: bool = False,
) -> ResearchProject:
    project = get_project_for_scope(
        tenant_id=tenant_id,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label=action_label,
        lock_for_update=lock_for_update,
        trusted_internal=trusted_internal,
    )
    if project.project_type != ResearchProjectType.INNOVATION:
        raise ValidationDomainError(
            "Innovation TRL and prototype workflows require an INNOVATION project."
        )
    if reject_terminal and project.status in TERMINAL_LINKED_PROJECT_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot modify innovation resources when project status is "
            f"'{project.status}'."
        )
    return project


def _validate_prototype_photo(
    *,
    tenant_id: uuid.UUID,
    photo_file_id: uuid.UUID | None,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    exclude_prototype_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> uuid.UUID | None:
    if photo_file_id is None:
        return None
    record = validate_researchops_file_for_linking(
        tenant_id=tenant_id,
        file_record_id=coerce_uuid(photo_file_id),
        lock_for_update=True,
        scope=scope,
        caller_membership_id=actor_membership_id,
        check_unlinked_ownership=True,
        exclude_prototype_id=exclude_prototype_id,
        ensure_unattached=True,
        allowed_resource_types=PROTOTYPE_PHOTO_RESOURCE_TYPES,
        allowed_extensions=PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
        trusted_internal=trusted_internal,
    )
    return record.id


def get_innovation_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> InnovationProject:
    """Retrieve the 1:1 InnovationProject extension for an INNOVATION project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_VIEW_PERMISSIONS,
        detail=(
            "Viewing innovation project details requires researchops.projects.view "
            "or researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = _require_innovation_project_parent(
        tenant_id=validated_tenant,
        project_id=project_id,
        scope=scope,
        action_label="Viewing innovation details for this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    extension = (
        InnovationProject.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id)
        .first()
    )
    if extension is None:
        raise ResourceNotFoundDomainError(
            "Innovation project extension record was not found for this project."
        )
    return cast(InnovationProject, extension)


def update_innovation_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    trl_level: int | Any = OUTPUT_UNSET,
    incubation_stage: str | Any = OUTPUT_UNSET,
    problem_statement: str | Any = OUTPUT_UNSET,
    target_sector: str | Any = OUTPUT_UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> InnovationProject:
    """Atomically update 1:1 InnovationProject TRL, stage, problem, and sector."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_MANAGE_PERMISSIONS,
        detail=(
            "Updating innovation project details requires "
            "researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        project = _require_innovation_project_parent(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Updating innovation details for this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
            reject_terminal=True,
        )
        extension = cast(
            InnovationProject | None,
            InnovationProject.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(research_project_id=project.id)
            .first(),
        )
        if extension is None:
            raise ResourceNotFoundDomainError(
                "Innovation project extension record was not found for this project."
            )

        assert_expected_updated_at(
            actual=extension.updated_at,
            expected=expected_updated_at,
            resource_label="Innovation project",
        )

        changes: dict[str, Any] = {"research_project_id": str(project.id)}
        mutated = False

        if trl_level is not OUTPUT_UNSET:
            clean_trl = validate_strict_int(
                trl_level,
                field_name="trl_level",
                min_value=INNOVATION_TRL_MIN,
                max_value=INNOVATION_TRL_MAX,
            )
            if clean_trl != extension.trl_level:
                changes["trl_level"] = {
                    "before": extension.trl_level,
                    "after": clean_trl,
                }
                extension.trl_level = clean_trl
                mutated = True

        if incubation_stage is not OUTPUT_UNSET:
            clean_stage = (incubation_stage or "").strip()
            if clean_stage not in IncubationStage.values:
                raise ValidationDomainError(
                    f"Unsupported incubation_stage '{incubation_stage}'."
                )
            if clean_stage != extension.incubation_stage:
                changes["incubation_stage"] = {
                    "before": extension.incubation_stage,
                    "after": clean_stage,
                }
                extension.incubation_stage = clean_stage
                mutated = True

        if problem_statement is not OUTPUT_UNSET:
            clean_problem = validate_clean_text(
                problem_statement,
                field_name="problem_statement",
                max_length=5000,
                required=False,
            )
            if clean_problem != extension.problem_statement:
                changes["problem_statement"] = {
                    "before": extension.problem_statement,
                    "after": clean_problem,
                }
                extension.problem_statement = clean_problem
                mutated = True

        if target_sector is not OUTPUT_UNSET:
            clean_sector = validate_clean_text(
                target_sector,
                field_name="target_sector",
                max_length=MAX_INNOVATION_TARGET_SECTOR_LENGTH,
                required=False,
            )
            if clean_sector != extension.target_sector:
                changes["target_sector"] = {
                    "before": extension.target_sector,
                    "after": clean_sector,
                }
                extension.target_sector = clean_sector
                mutated = True

        if not mutated:
            raise ValidationDomainError(
                "Provide at least one innovation field to update."
            )

        extension.clean_fields()
        extension.clean()
        extension.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=INNOVATION_AUDIT_ACTION_UPDATED,
            resource_type="innovation_project",
            resource_id=extension.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return extension


def list_prototype_records_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[PrototypeRecord]:
    """Return scoped PrototypeRecord queryset under an INNOVATION parent project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_VIEW_PERMISSIONS,
        detail=(
            "Viewing prototypes requires researchops.projects.view "
            "or researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = _require_innovation_project_parent(
        tenant_id=validated_tenant,
        project_id=project_id,
        scope=scope,
        action_label="Listing prototypes for this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    qs = PrototypeRecord.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if status is not None:
        clean_status = status.strip()
        if clean_status not in PrototypeStatus.values:
            raise ValidationDomainError(f"Invalid prototype status '{status}'.")
        qs = qs.filter(status=clean_status)
    if search:
        clean_search = search.strip()
        if clean_search:
            qs = qs.filter(name__icontains=clean_search)
    return qs.order_by("-created_at", "id")


def list_prototype_records(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> list[PrototypeRecord]:
    """Return list of PrototypeRecord rows for a scoped INNOVATION project."""
    return list(
        list_prototype_records_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            caller_permissions=caller_permissions,
            status=status,
            search=search,
            trusted_internal=trusted_internal,
        )
    )


def get_prototype_record(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    prototype_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> PrototypeRecord:
    """Retrieve a single PrototypeRecord under a scoped INNOVATION parent project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_VIEW_PERMISSIONS,
        detail=(
            "Viewing prototypes requires researchops.projects.view "
            "or researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = _require_innovation_project_parent(
        tenant_id=validated_tenant,
        project_id=project_id,
        scope=scope,
        action_label="Viewing prototype for this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    proto = (
        PrototypeRecord.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id, id=coerce_uuid(prototype_id))
        .first()
    )
    if proto is None:
        raise ResourceNotFoundDomainError(
            "Prototype record was not found on this innovation project."
        )
    return cast(PrototypeRecord, proto)


def create_prototype_record(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    name: str,
    version_label: str = "v1.0",
    description: str = "",
    demonstration_date: date | None = None,
    status: str = PrototypeStatus.IN_BUILD,
    photo_file_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> PrototypeRecord:
    """Create a PrototypeRecord strictly under an active INNOVATION project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_MANAGE_PERMISSIONS,
        detail=(
            "Recording prototypes requires researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    clean_name = validate_clean_text(
        name, field_name="name", max_length=MAX_PROTOTYPE_NAME_LENGTH
    )
    clean_version = validate_clean_text(
        version_label,
        field_name="version_label",
        max_length=MAX_PROTOTYPE_VERSION_LABEL_LENGTH,
    )
    clean_desc = validate_clean_text(
        description, field_name="description", max_length=5000, required=False
    )
    clean_status = (status or "").strip()
    if clean_status not in PrototypeStatus.values:
        raise ValidationDomainError(f"Unsupported prototype status '{status}'.")
    if demonstration_date is not None and not isinstance(demonstration_date, date):
        raise ValidationDomainError("demonstration_date must be a valid calendar date.")

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        project = _require_innovation_project_parent(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Recording prototype on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
            reject_terminal=True,
        )
        validated_photo_id = _validate_prototype_photo(
            tenant_id=validated_tenant,
            photo_file_id=photo_file_id,
            scope=scope,
            actor_membership_id=actor.id,
            trusted_internal=trusted_internal,
        )

        proto = PrototypeRecord(
            tenant_id=validated_tenant,
            research_project_id=project.id,
            name=clean_name,
            version_label=clean_version,
            description=clean_desc,
            demonstration_date=demonstration_date,
            status=clean_status,
            photo_file_id=validated_photo_id,
        )
        proto.clean_fields()
        proto.clean()
        proto.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=PROTOTYPE_AUDIT_ACTION_CREATED,
            resource_type="prototype_record",
            resource_id=proto.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "research_project_id": str(project.id),
                "name": proto.name,
                "version_label": proto.version_label,
                "status": proto.status,
                "demonstration_date": (
                    proto.demonstration_date.isoformat()
                    if proto.demonstration_date
                    else None
                ),
                "photo_file_id": (
                    str(proto.photo_file_id) if proto.photo_file_id else None
                ),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return proto


def update_prototype_record(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    prototype_id: uuid.UUID,
    name: str | Any = OUTPUT_UNSET,
    version_label: str | Any = OUTPUT_UNSET,
    description: str | Any = OUTPUT_UNSET,
    demonstration_date: date | None | Any = OUTPUT_UNSET,
    status: str | Any = OUTPUT_UNSET,
    photo_file_id: uuid.UUID | None | Any = OUTPUT_UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> PrototypeRecord:
    """Update a PrototypeRecord using deterministic parent-first row locking."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INNOVATION_MANAGE_PERMISSIONS,
        detail=(
            "Updating prototypes requires researchops.innovation.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if not trusted_internal:
        require_writable_subscription(tenant_id=validated_tenant)

    with transaction.atomic():
        actor = require_active_membership(
            tenant_id=validated_tenant,
            membership_id=actor_membership_id,
            field_label="Actor membership",
        )
        project = _require_innovation_project_parent(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Updating prototype on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
            reject_terminal=True,
        )
        proto = cast(
            PrototypeRecord | None,
            PrototypeRecord.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(research_project_id=project.id, id=coerce_uuid(prototype_id))
            .first(),
        )
        if proto is None:
            raise ResourceNotFoundDomainError(
                "Prototype record was not found on this innovation project."
            )

        assert_expected_updated_at(
            actual=proto.updated_at,
            expected=expected_updated_at,
            resource_label="Prototype record",
        )

        changes: dict[str, Any] = {"research_project_id": str(project.id)}
        mutated = False

        if name is not OUTPUT_UNSET:
            clean_name = validate_clean_text(
                name, field_name="name", max_length=MAX_PROTOTYPE_NAME_LENGTH
            )
            if clean_name != proto.name:
                changes["name"] = {"before": proto.name, "after": clean_name}
                proto.name = clean_name
                mutated = True

        if version_label is not OUTPUT_UNSET:
            clean_version = validate_clean_text(
                version_label,
                field_name="version_label",
                max_length=MAX_PROTOTYPE_VERSION_LABEL_LENGTH,
            )
            if clean_version != proto.version_label:
                changes["version_label"] = {
                    "before": proto.version_label,
                    "after": clean_version,
                }
                proto.version_label = clean_version
                mutated = True

        if description is not OUTPUT_UNSET:
            clean_desc = validate_clean_text(
                description, field_name="description", max_length=5000, required=False
            )
            if clean_desc != proto.description:
                changes["description"] = {
                    "before": proto.description,
                    "after": clean_desc,
                }
                proto.description = clean_desc
                mutated = True

        if demonstration_date is not OUTPUT_UNSET:
            if demonstration_date is not None and not isinstance(
                demonstration_date, date
            ):
                raise ValidationDomainError(
                    "demonstration_date must be a valid calendar date."
                )
            if demonstration_date != proto.demonstration_date:
                changes["demonstration_date"] = {
                    "before": (
                        proto.demonstration_date.isoformat()
                        if proto.demonstration_date
                        else None
                    ),
                    "after": (
                        demonstration_date.isoformat() if demonstration_date else None
                    ),
                }
                proto.demonstration_date = demonstration_date
                mutated = True

        if status is not OUTPUT_UNSET:
            clean_status = (status or "").strip()
            if clean_status not in PrototypeStatus.values:
                raise ValidationDomainError(f"Unsupported prototype status '{status}'.")
            if clean_status != proto.status:
                changes["status"] = {"before": proto.status, "after": clean_status}
                proto.status = clean_status
                mutated = True

        if photo_file_id is not OUTPUT_UNSET:
            new_photo_id = (
                coerce_uuid(photo_file_id) if photo_file_id is not None else None
            )
            if new_photo_id != proto.photo_file_id:
                validated_photo_id = _validate_prototype_photo(
                    tenant_id=validated_tenant,
                    photo_file_id=new_photo_id,
                    scope=scope,
                    actor_membership_id=actor.id,
                    exclude_prototype_id=proto.id,
                    trusted_internal=trusted_internal,
                )
                changes["photo_file_id"] = {
                    "before": (
                        str(proto.photo_file_id) if proto.photo_file_id else None
                    ),
                    "after": (str(validated_photo_id) if validated_photo_id else None),
                }
                proto.photo_file_id = validated_photo_id
                mutated = True

        if not mutated:
            raise ValidationDomainError(
                "Provide at least one prototype field to update."
            )

        proto.clean_fields()
        proto.clean()
        proto.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=PROTOTYPE_AUDIT_ACTION_UPDATED,
            resource_type="prototype_record",
            resource_id=proto.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return proto
