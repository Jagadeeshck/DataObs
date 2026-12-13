from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from .permissions import Permission


@dataclass(frozen=True, order=True)
class TenantAccess:
    tenant_id: str
    environments: frozenset[str]


@dataclass(frozen=True)
class Principal:
    subject: str
    issuer: str
    principal_type: str
    display_name: str | None = None
    username: str | None = None
    groups: frozenset[str] = frozenset()
    token_id: str | None = None
    authentication_time: datetime | None = None
    expires_at: datetime | None = None
    roles: frozenset[str] = frozenset()
    permissions: frozenset[Permission] = frozenset()
    tenant_access: frozenset[TenantAccess] = frozenset()
    active_tenant: str | None = None
    active_environment: str | None = None
    is_service: bool = False
    client_id: str | None = None
    acr: str | None = None
    amr: frozenset[str] = frozenset()
    elevation_grant_id: str | None = None

    @property
    def authorised_tenants(self) -> frozenset[str]:
        return frozenset(access.tenant_id for access in self.tenant_access)

    def with_context(self, tenant: str, environment: str | None) -> Principal:
        return replace(self, active_tenant=tenant, active_environment=environment)

    def with_elevation(
        self, grant_id: str, permissions: frozenset[Permission], roles: frozenset[str] = frozenset()
    ) -> Principal:
        """Return a copy that additionally holds an active grant's (already bounded) authority."""
        return replace(
            self,
            permissions=self.permissions | permissions,
            roles=self.roles | roles,
            elevation_grant_id=grant_id,
        )


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    environment: str | None
    principal_subject: str
    request_id: str
    trace_id: str | None = None
    authorisation_source: str = "validated_identity"


@dataclass(frozen=True)
class EffectiveAuthorization:
    tenant_id: str
    environment: str | None
    roles: frozenset[str]
    permissions: frozenset[Permission]
    authorization_sources: frozenset[str]
    binding_ids: frozenset[str]
