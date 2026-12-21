"""Layer-3 outbox consumer registration & integration bridge."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.outbox.models import OutboxEvent
from apps.outbox.registry import OutboxConsumerRegistry, outbox_registry
from config.db_routers import is_platform_admin_db_context

logger = logging.getLogger("labops.integrations")

INTEGRATION_DISPATCH_CONSUMER_NAME: Final[str] = "integrations_dispatch_v1"
INTEGRATION_EVENT_PREFIX: Final[str] = "integrations."


@dataclass(frozen=True, slots=True)
class IntegrationConsumerSpec:
    """Metadata descriptor for a Layer-3 registered outbox consumer."""

    consumer_name: str
    pattern: str
    owner_module: str
    description: str


DEFAULT_INTEGRATION_CONSUMERS: Final[tuple[IntegrationConsumerSpec, ...]] = (
    IntegrationConsumerSpec(
        consumer_name=INTEGRATION_DISPATCH_CONSUMER_NAME,
        pattern="integrations.*",
        owner_module="apps.integrations",
        description=(
            "Idempotent Layer-3 integration event trace & contract envelope consumer."
        ),
    ),
)


def handle_integration_outbox_event(event: OutboxEvent) -> None:
    """Process `integrations.*` outbox events idempotently inside verified RLS."""
    if event.tenant_id is not None:
        expected_tenant = coerce_uuid(event.tenant_id)
        bound = active_tenant_id()
        if bound is None or bound != expected_tenant:
            raise TenantContextMissingError(
                "Integration outbox consumer requires matching active tenant_context()."
            )
    elif not is_platform_admin_db_context():
        raise TenantContextMissingError(
            "Global integration outbox consumer requires platform_admin_db_context()."
        )

    payload = event.payload if isinstance(event.payload, dict) else {}
    schema_version = payload.get("schema_version", 1)
    correlation_id = str(payload.get("correlation_id") or "")
    logger.info(
        "Integration outbox consumer processed event_id=%s event_type=%s "
        "aggregate_type=%s aggregate_id=%s schema_version=%s correlation_id=%s",
        event.id,
        event.event_type,
        event.aggregate_type,
        event.aggregate_id,
        schema_version,
        correlation_id,
    )


def register_default_consumers(
    registry: OutboxConsumerRegistry | None = None,
) -> tuple[IntegrationConsumerSpec, ...]:
    """Register baseline Layer-3 consumers onto apps.outbox.registry cleanly."""
    target_registry = registry if registry is not None else outbox_registry
    for spec in DEFAULT_INTEGRATION_CONSUMERS:
        target_registry.register(
            consumer_name=spec.consumer_name,
            pattern=spec.pattern,
            handler=handle_integration_outbox_event,
        )
    return DEFAULT_INTEGRATION_CONSUMERS


def get_registered_integration_consumers(
    registry: OutboxConsumerRegistry | None = None,
) -> list[dict[str, str]]:
    """Return active Layer-3 integration consumer specs confirmed in registry."""
    target_registry = registry if registry is not None else outbox_registry
    active: list[dict[str, str]] = []
    for spec in DEFAULT_INTEGRATION_CONSUMERS:
        probe_event = (
            spec.pattern[:-1] + "probe" if spec.pattern.endswith(".*") else spec.pattern
        )
        registered_names = {
            h.consumer_name for h in target_registry.get_handlers(probe_event)
        }
        if spec.consumer_name in registered_names:
            active.append(
                {
                    "consumer_name": spec.consumer_name,
                    "pattern": spec.pattern,
                    "owner_module": spec.owner_module,
                    "description": spec.description,
                }
            )
    return active
