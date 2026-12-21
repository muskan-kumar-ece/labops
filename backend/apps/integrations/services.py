"""Layer-3 cross-module orchestration & transactional outbox contract services."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Final

from apps.core.exceptions import ValidationDomainError
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.integrations.consumers import (
    INTEGRATION_EVENT_PREFIX,
    get_registered_integration_consumers,
)
from apps.integrations.selectors import (
    ResearchProjectIntegrationSummary,
    get_research_project_integration_summary,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.registry import OutboxConsumerRegistry
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver


@dataclass(frozen=True, slots=True)
class PublicModuleContractSpec:
    """Published cross-module interface descriptor enforced by Layer 3 DAG rules."""

    contract_id: str
    provider_module: str
    entrypoint: str
    access_mode: str
    summary: str


PUBLIC_MODULE_CONTRACTS: Final[tuple[PublicModuleContractSpec, ...]] = (
    PublicModuleContractSpec(
        contract_id="researchops.project_summaries",
        provider_module="apps.researchops.selectors",
        entrypoint="get_research_project_summaries_by_ids",
        access_mode="READ_ONLY",
        summary=(
            "Authoritative ResearchProject read projection consumed by LabOps & "
            "IndustryOps without direct cross-module ORM queries (GOV-036)."
        ),
    ),
    PublicModuleContractSpec(
        contract_id="researchops.project_stakeholders",
        provider_module="apps.researchops.selectors",
        entrypoint="get_research_project_stakeholder_membership_ids",
        access_mode="READ_ONLY",
        summary=(
            "Verified active tenant PI and guide membership lookup consumed by "
            "LabOps outage alerts without direct ResearchOps ORM access."
        ),
    ),
    PublicModuleContractSpec(
        contract_id="industryops.sponsorship_indicator",
        provider_module="apps.industryops.selectors",
        entrypoint="get_research_project_sponsorship_indicator",
        access_mode="READ_ONLY",
        summary=(
            "Non-financial M6-PO-10-A6 sponsorship indicator omitting "
            "sponsorship_amount_paise per M6-PO-10-A4."
        ),
    ),
    PublicModuleContractSpec(
        contract_id="labops.project_usage",
        provider_module="apps.labops.selectors",
        entrypoint="list_bookings / list_stock_transactions",
        access_mode="READ_ONLY",
        summary=(
            "ScopeResolver-filtered LabOps booking and stock ledger read projections "
            "attributed to research_project_id."
        ),
    ),
    PublicModuleContractSpec(
        contract_id="outbox.transactional_dispatch",
        provider_module="apps.outbox.services",
        entrypoint="OutboxService.publish / dispatch_outbox_batch",
        access_mode="EVENT_DRIVEN",
        summary=(
            "Atomic transactional outbox publishing and SKIP LOCKED idempotent "
            "multi-consumer dispatch."
        ),
    ),
)


def get_research_project_integration_overview(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
) -> ResearchProjectIntegrationSummary:
    """Delegate scoped read composition cleanly through integrations.selectors."""
    return get_research_project_integration_summary(
        tenant_id=tenant_id,
        project_id=project_id,
        scope=scope,
        caller_permissions=caller_permissions,
    )


def publish_integration_event(
    *,
    tenant_id: uuid.UUID | str,
    event_type: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID | str,
    data: dict[str, Any],
    idempotency_key: str,
    actor_user_id: uuid.UUID | str | None = None,
    actor_membership_id: uuid.UUID | str | None = None,
    correlation_id: str | None = None,
    schedule_kick: bool = True,
) -> OutboxEvent:
    """Publish a tenant-scoped `integrations.*` event atomically via OutboxService."""
    validated_tenant = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated_tenant:
        raise TenantContextMissingError(
            "Publishing integration events requires matching active tenant_context()."
        )
    clean_type = (event_type or "").strip()
    if not clean_type.startswith(INTEGRATION_EVENT_PREFIX):
        raise ValidationDomainError(
            "Integration outbox events must use the 'integrations.*' namespace."
        )
    return OutboxService.publish(
        tenant_id=validated_tenant,
        event_type=clean_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        data=data,
        idempotency_key=idempotency_key,
        actor_user_id=actor_user_id,
        actor_membership_id=actor_membership_id,
        correlation_id=correlation_id,
        schedule_kick=schedule_kick,
    )


def list_integration_contract_catalog(
    *,
    registry: OutboxConsumerRegistry | None = None,
) -> dict[str, Any]:
    """Return active Layer-3 public contracts and registered outbox consumers."""
    return {
        "contracts": [
            {
                "contract_id": c.contract_id,
                "provider_module": c.provider_module,
                "entrypoint": c.entrypoint,
                "access_mode": c.access_mode,
                "summary": c.summary,
            }
            for c in PUBLIC_MODULE_CONTRACTS
        ],
        "outbox_consumers": get_registered_integration_consumers(registry=registry),
    }
