"""Development/test-only privileged-access repository (the same contract as the Elasticsearch adapter)."""

from __future__ import annotations

from datetime import datetime
from threading import RLock
from typing import List

from src.security.privileged_access import BreakGlassGrant

from .privileged_access_repository import GrantConflict, GrantNotFound


class InMemoryPrivilegedAccessRepository:
    def __init__(self) -> None:
        self._grants: dict[str, BreakGlassGrant] = {}
        self._lock = RLock()

    def create(self, grant: BreakGlassGrant) -> tuple[BreakGlassGrant, bool]:
        with self._lock:
            existing = self._grants.get(grant.grant_id)
            if existing is None:
                self._grants[grant.grant_id] = grant
                return grant, True
            if existing.tenant_id == grant.tenant_id and self._same_request(existing, grant):
                return existing, False
            raise GrantConflict("grant already exists with different content")

    @staticmethod
    def _same_request(left: BreakGlassGrant, right: BreakGlassGrant) -> bool:
        fields = (
            "kind",
            "requester",
            "requester_issuer",
            "tenant_id",
            "environment",
            "permissions",
            "roles",
            "justification",
            "change_reference",
            "starts_at",
            "expires_at",
            "risk",
        )
        return all(getattr(left, field) == getattr(right, field) for field in fields)

    def get(self, grant_id: str, tenant_id: str) -> BreakGlassGrant:
        with self._lock:
            grant = self._grants.get(grant_id)
            if grant is None or grant.tenant_id != tenant_id:
                raise GrantNotFound("grant not found")
            return grant

    def locate(self, grant_id: str) -> str | None:
        with self._lock:
            grant = self._grants.get(grant_id)
            return grant.tenant_id if grant else None

    def list(
        self,
        tenant_id: str,
        *,
        environment: str | None = None,
        states: frozenset[str] | None = None,
        requester: tuple[str, str] | None = None,
        limit: int = 100,
        after: str | None = None,
    ) -> tuple[List[BreakGlassGrant], str | None]:
        with self._lock:
            values = sorted(
                (
                    g
                    for g in self._grants.values()
                    if g.tenant_id == tenant_id
                    and (environment is None or g.environment == environment)
                    and (states is None or g.state.value in states)
                    and (requester is None or (g.requester_issuer, g.requester) == requester)
                ),
                key=lambda g: g.grant_id,
            )
        if after:
            values = [g for g in values if g.grant_id > after]
        size = max(1, min(limit, 200))
        return values[:size], (values[size - 1].grant_id if len(values) > size else None)

    def update(self, grant: BreakGlassGrant, expected_etag: str) -> BreakGlassGrant:
        with self._lock:
            current = self.get(grant.grant_id, grant.tenant_id)
            if current.etag != expected_etag:
                raise GrantConflict("grant ETag mismatch")
            self._grants[grant.grant_id] = grant
            return grant

    def find_active(
        self, *, issuer: str, subject: str, tenant_id: str, environment: str, now: datetime
    ) -> List[BreakGlassGrant]:
        with self._lock:
            return sorted(
                (
                    g
                    for g in self._grants.values()
                    if g.tenant_id == tenant_id
                    and g.environment == environment
                    and g.requester_issuer == issuer
                    and g.requester == subject
                    and g.state.value == "active"
                    and g.expires_at > now
                ),
                key=lambda g: g.grant_id,
            )[:10]
