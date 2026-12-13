from __future__ import annotations

from datetime import datetime
from typing import Any, List

from src.security.privileged_access import BreakGlassGrant

from .privileged_access_repository import PRIVILEGED_ACCESS_ALIAS, GrantConflict, GrantNotFound

# Mutable index alias released by migration 0041. Callers cannot override it.
__all__ = ["PRIVILEGED_ACCESS_ALIAS", "ElasticsearchPrivilegedAccessRepository"]

_REPLAY_FIELDS = (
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


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


class ElasticsearchPrivilegedAccessRepository:
    def __init__(self, client: Any, *, request_timeout: float = 10.0, max_page_size: int = 200):
        self.client, self.request_timeout, self.max_page_size = client, request_timeout, max_page_size

    @staticmethod
    def _grant(source: dict) -> BreakGlassGrant:
        return BreakGlassGrant.from_document(source)

    def create(self, grant: BreakGlassGrant) -> tuple[BreakGlassGrant, bool]:
        try:
            self.client.create(
                index=PRIVILEGED_ACCESS_ALIAS,
                id=grant.grant_id,
                document=grant.document(),
                refresh="wait_for",
                request_timeout=self.request_timeout,
            )
            return grant, True
        except Exception as exc:
            if getattr(exc, "status_code", None) != 409:
                raise
        existing = self.get(grant.grant_id, grant.tenant_id)
        wanted, found = grant.document(), existing.document()
        if all(wanted.get(field) == found.get(field) for field in _REPLAY_FIELDS):
            return existing, False
        raise GrantConflict("grant already exists with different content")

    def get(self, grant_id: str, tenant_id: str) -> BreakGlassGrant:
        try:
            result = self.client.get(index=PRIVILEGED_ACCESS_ALIAS, id=grant_id, request_timeout=self.request_timeout)
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                raise GrantNotFound("grant not found") from exc
            raise
        grant = self._grant(result["_source"])
        if grant.tenant_id != tenant_id:
            raise GrantNotFound("grant not found")
        return grant

    def locate(self, grant_id: str) -> str | None:
        try:
            result = self.client.get(index=PRIVILEGED_ACCESS_ALIAS, id=grant_id, request_timeout=self.request_timeout)
        except Exception as exc:
            if getattr(exc, "status_code", None) == 404:
                return None
            raise
        return str(result["_source"].get("tenant_id") or "") or None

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
        size = max(1, min(limit, self.max_page_size))
        filters: list[dict] = [{"term": {"tenant_id": tenant_id}}]
        if environment:
            filters.append({"term": {"environment": environment}})
        if states:
            filters.append({"terms": {"state": sorted(states)}})
        if requester:
            filters += [{"term": {"requester_issuer": requester[0]}}, {"term": {"requester": requester[1]}}]
        body: dict[str, Any] = {
            "size": size + 1,
            "query": {"bool": {"filter": filters}},
            "sort": [{"grant_id": "asc"}],
            "_source": True,
        }
        if after:
            body["search_after"] = [after]
        result = self.client.search(index=PRIVILEGED_ACCESS_ALIAS, body=body, request_timeout=self.request_timeout)
        values = [self._grant(hit["_source"]) for hit in result["hits"]["hits"]]
        return values[:size], (values[size - 1].grant_id if len(values) > size else None)

    def update(self, grant: BreakGlassGrant, expected_etag: str) -> BreakGlassGrant:
        self.get(grant.grant_id, grant.tenant_id)
        # The etag is compared again inside the update script, so concurrent writers cannot both succeed.
        script = {
            "lang": "painless",
            "source": "if (ctx._source.etag != params.expected) { ctx.op='none'; } else { ctx._source=params.doc; }",
            "params": {"expected": expected_etag, "doc": grant.document()},
        }
        result = self.client.update(
            index=PRIVILEGED_ACCESS_ALIAS,
            id=grant.grant_id,
            script=script,
            refresh="wait_for",
            request_timeout=self.request_timeout,
        )
        if result.get("result") == "noop":
            raise GrantConflict("concurrent grant update")
        return grant

    def find_active(
        self, *, issuer: str, subject: str, tenant_id: str, environment: str, now: datetime
    ) -> List[BreakGlassGrant]:
        result = self.client.search(
            index=PRIVILEGED_ACCESS_ALIAS,
            size=10,
            query={
                "bool": {
                    "filter": [
                        {"term": {"tenant_id": tenant_id}},
                        {"term": {"environment": environment}},
                        {"term": {"requester_issuer": issuer}},
                        {"term": {"requester": subject}},
                        {"term": {"state": "active"}},
                        {"range": {"expires_at": {"gt": _iso(now)}}},
                    ]
                }
            },
            sort=[{"grant_id": "asc"}],
            request_timeout=self.request_timeout,
        )
        return [self._grant(hit["_source"]) for hit in result["hits"]["hits"]]
