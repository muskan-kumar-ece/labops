"""Audit trail persistence service with mandatory credential/PII redaction."""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

from apps.audit.models import AuditLog, PlatformAuditLog
from apps.core.logging import get_current_request_id, sanitize_audit_payload
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


def _normalize_ip(ip_address: str | None) -> str | None:
    """Safely parse client IP (including multi-hop X-Forwarded-For chains)."""
    if not ip_address:
        return None
    raw_hop = ip_address.split(",")[0].strip()
    if not raw_hop:
        return None
    # Strip optional [IPv6]:port or IPv4:port without masking parse validation
    if raw_hop.startswith("[") and "]" in raw_hop:
        raw_hop = raw_hop[1 : raw_hop.index("]")]
    elif raw_hop.count(":") == 1 and "." in raw_hop:
        raw_hop = raw_hop.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(raw_hop))
    except ValueError:
        return None


class AuditService:
    """Append-only audit writer enforcing redaction and tenant/admin isolation."""

    @staticmethod
    def log_tenant_event(
        *,
        tenant_id: uuid.UUID | str,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | str | None = None,
        actor_user_id: uuid.UUID | str | None = None,
        actor_membership_id: uuid.UUID | str | None = None,
        changes: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str = "",
        request_id: str | None = None,
    ) -> AuditLog:
        """Record a redacted tenant-scoped audit entry into audit_logs."""
        validated_tenant = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                "AuditService.log_tenant_event() requires active tenant_context()."
            )
        if bound != validated_tenant:
            raise TenantContextMissingError(
                "Audit event tenant_id does not match active tenant_context()."
            )

        clean_action = action.strip()[:100]
        clean_resource_type = resource_type.strip()[:64]
        if not clean_action or not clean_resource_type:
            raise ValueError("Audit action and resource_type must be non-empty.")

        resolved_req_id = (request_id or get_current_request_id() or "").strip()[:64]
        entry = AuditLog(
            tenant_id=validated_tenant,
            actor_user_id=coerce_uuid(actor_user_id) if actor_user_id else None,
            actor_membership_id=(
                coerce_uuid(actor_membership_id) if actor_membership_id else None
            ),
            action=clean_action,
            resource_type=clean_resource_type,
            resource_id=coerce_uuid(resource_id) if resource_id else None,
            changes=sanitize_audit_payload(changes),
            ip_address=_normalize_ip(ip_address),
            user_agent=(user_agent or "")[:512],
            request_id=resolved_req_id,
        )
        entry.save()
        return entry

    @staticmethod
    def log(
        *,
        tenant_id: uuid.UUID | str,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | str | None = None,
        actor_user_id: uuid.UUID | str | None = None,
        actor_membership_id: uuid.UUID | str | None = None,
        changes: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str = "",
        request_id: str | None = None,
    ) -> AuditLog:
        """Convenience alias for log_tenant_event."""
        return AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

    @staticmethod
    def log_platform_event(
        *,
        actor_user_id: uuid.UUID | str,
        action: str,
        reason: str,
        target_tenant_id: uuid.UUID | str | None = None,
        metadata: dict[str, Any] | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> PlatformAuditLog:
        """Record a redacted control-plane event under platform_admin_db_context()."""
        if not is_platform_admin_db_context():
            raise PermissionError(
                "Platform audit writes require platform_admin_db_context()."
            )

        clean_action = action.strip()[:100]
        clean_reason = reason.strip()
        if not clean_action:
            raise ValueError("Platform audit action must be non-empty.")
        if not clean_reason:
            raise ValueError("Platform audit reason is mandatory.")

        resolved_req_id = (request_id or get_current_request_id() or "").strip()[:64]
        entry = PlatformAuditLog(
            actor_user_id=coerce_uuid(actor_user_id),
            target_tenant_id=(
                coerce_uuid(target_tenant_id) if target_tenant_id else None
            ),
            action=clean_action,
            reason=clean_reason,
            metadata=sanitize_audit_payload(metadata),
            ip_address=_normalize_ip(ip_address),
            request_id=resolved_req_id,
        )
        entry.save()
        return entry
