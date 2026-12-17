"""Create-only IndustryOps CompanyInteraction logging services."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from django.db import transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import ResourceNotFoundDomainError, ValidationDomainError
from apps.industryops.enums import InteractionType
from apps.industryops.models import CompanyContact, CompanyInteraction
from apps.industryops.services.access import (
    COMPANY_WRITE_PERMISSIONS,
    assert_has_any_permission,
    get_company_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    run_model_clean,
)
from apps.permissions.evaluator import ScopeResolver

MAX_INTERACTION_SUBJECT_LENGTH: Final[int] = 200

__all__ = [
    "MAX_INTERACTION_SUBJECT_LENGTH",
    "log_company_interaction",
]


def log_company_interaction(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    interaction_type: str,
    subject: str,
    notes: str = "",
    contact_id: uuid.UUID | None = None,
    occurred_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> CompanyInteraction:
    """Append a chronological CompanyInteraction record (create-only)."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Logging company interactions requires "
            "industryops.companies.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if interaction_type not in InteractionType.values:
        raise ValidationDomainError(
            f"Unsupported interaction type '{interaction_type}'.",
            field_errors={
                "interaction_type": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": f"Invalid interaction_type '{interaction_type}'.",
                    }
                ]
            },
        )

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Logging interactions for this partner company",
            lock_for_update=False,
            trusted_internal=trusted_internal,
        )

        validated_contact_id: uuid.UUID | None = None
        if contact_id is not None:
            contact = (
                CompanyContact.objects.for_tenant(validated_tenant)
                .filter(id=contact_id, company_id=company.id)
                .first()
            )
            if contact is None:
                raise ResourceNotFoundDomainError(
                    "Referenced company contact was not found for this partner company."
                )
            if not contact.is_active:
                raise ValidationDomainError(
                    "Interactions cannot be logged against an inactive "
                    "company contact.",
                    field_errors={
                        "contact_id": [
                            {
                                "code": "INACTIVE_CONTACT",
                                "message": "Selected contact is inactive.",
                            }
                        ]
                    },
                )
            validated_contact_id = contact.id

        effective_occurred_at = occurred_at or timezone.now()
        interaction = CompanyInteraction(
            tenant_id=validated_tenant,
            company_id=company.id,
            contact_id=validated_contact_id,
            interaction_type=interaction_type,
            subject=subject,
            notes=notes,
            occurred_at=effective_occurred_at,
            logged_by_membership_id=actor.id,
        )
        run_model_clean(interaction)
        interaction.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.company_interaction.logged",
            resource_type="company",
            resource_id=company.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "interaction_id": str(interaction.id),
                "interaction_type": interaction.interaction_type,
                "contact_id": str(validated_contact_id)
                if validated_contact_id
                else None,
                "subject": interaction.subject,
                "occurred_at": interaction.occurred_at.isoformat(),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return interaction
