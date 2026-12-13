from __future__ import annotations

from datetime import datetime
from typing import List, Protocol

from src.security.privileged_access import BreakGlassGrant

PRIVILEGED_ACCESS_ALIAS = "dataobs-privileged-access-grants-v1"


class PrivilegedAccessRepositoryError(Exception):
    """Base error safe for translation to an API error."""


class GrantNotFound(PrivilegedAccessRepositoryError):
    pass


class GrantConflict(PrivilegedAccessRepositoryError):
    pass


class PrivilegedAccessRepository(Protocol):
    def create(self, grant: BreakGlassGrant) -> tuple[BreakGlassGrant, bool]:
        """Idempotently create. Returns (stored grant, created). Different content under the same id conflicts."""

    def get(self, grant_id: str, tenant_id: str) -> BreakGlassGrant:
        """Raises GrantNotFound when absent or owned by another tenant."""

    def list(
        self,
        tenant_id: str,
        *,
        environment: str | None = None,
        states: frozenset[str] | None = None,
        requester: tuple[str, str] | None = None,
        limit: int = 100,
        after: str | None = None,
    ) -> tuple[List[BreakGlassGrant], str | None]: ...

    def locate(self, grant_id: str) -> str | None:
        """Owning tenant id of a grant, or None. Used only to classify (and audit) cross-tenant attempts."""

    def update(self, grant: BreakGlassGrant, expected_etag: str) -> BreakGlassGrant:
        """Atomic compare-and-set on etag. Raises GrantNotFound or GrantConflict."""

    def find_active(
        self, *, issuer: str, subject: str, tenant_id: str, environment: str, now: datetime
    ) -> List[BreakGlassGrant]: ...
