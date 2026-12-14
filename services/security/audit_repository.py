from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Protocol

SECURITY_EVENT_DATA_STREAM = "logs-dataobs.security-event-default"

SECURITY_ACTIONS = frozenset(
    {
        "authentication_failed",
        "permission_denied",
        "tenant_access_denied",
        "environment_access_denied",
        "role_binding_created",
        "role_binding_updated",
        "role_binding_disabled",
        "platform_operations_viewed",
        "role_escalation_denied",
        "last_administrator_protection_triggered",
        "security_configuration_rejected",
        "service_principal_denied",
        "OIDC_key_refresh_failed",
        "privileged_access_requested",
        "privileged_access_approved",
        "privileged_access_rejected",
        "privileged_access_activated",
        "privileged_access_revoked",
        "privileged_access_expired",
        "privileged_access_reviewed",
        "privileged_access_closed",
        "privileged_access_used",
        "privileged_access_denied",
        "privileged_access_strong_auth_failed",
        "platform_environment_created",
        "platform_environment_transitioned",
        "platform_cluster_registered",
        "platform_installation_registered",
        "platform_tenant_requested",
        "platform_tenant_deletion_approved",
        "platform_tenant_transitioned",
        "platform_deployment_plan_created",
        "platform_deployment_plan_transitioned",
        "platform_promotion_validated",
    }
)


MAX_FIELD_LENGTH = 256


class AuditEventInvalid(ValueError):
    """Raised when an event lacks the tenant/environment scope required for a durable write."""


@dataclass(frozen=True)
class AuditEvent:
    event_action: str
    event_outcome: str
    reason_code: str
    request_id: str
    event_category: str = "authentication"
    timestamp: str = ""
    trace_id: str | None = None
    principal_subject: str | None = None
    principal_type: str | None = None
    issuer: str | None = None
    tenant_id: str | None = None
    environment: str | None = None
    binding_id: str | None = None
    route: str | None = None
    http_method: str | None = None
    source_ip_hash: str | None = None
    user_agent_hash: str | None = None
    grant_id: str | None = None
    grant_kind: str | None = None
    from_state: str | None = None
    to_state: str | None = None
    approver_subject: str | None = None
    acr: str | None = None
    auth_age_seconds: int | None = None
    permission_used: str | None = None
    schema_version: str = "v1"

    def document(self) -> dict:
        value = {
            k: (v[:MAX_FIELD_LENGTH] if isinstance(v, str) else v) for k, v in asdict(self).items() if v is not None
        }
        value["@timestamp"] = value.pop("timestamp") or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return value


class AuditRepository(Protocol):
    def append(self, event: AuditEvent) -> None: ...
