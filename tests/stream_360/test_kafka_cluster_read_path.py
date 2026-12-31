"""The legacy Kafka cluster routes read what the observer persisted, scoped by tenant and environment.

The documents are written by the real observer repository. The Elasticsearch double maps the observer's
``-write`` aliases to the ``-read`` aliases and matches ``term`` clauses on the exact field name, like the
strict keyword mapping: a ``.keyword`` subfield does not exist there.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock

import pytest
from elasticsearch import ApiError, NotFoundError
from fastapi.testclient import TestClient

from services.kafka_observer.repository import ElasticsearchObserverRepository
from services.product_query import ElasticsearchConsoleRepository
from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles
from tests.test_data_observability import settings

ROUTE = "/api/v1/kafka/clusters"


class TokenAuthenticator:
    def authenticate(self, token):
        if token not in {"tenant-a", "tenant-b"}:
            raise SecurityError("token_missing", "Valid authentication is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            token,
            "test:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(token, frozenset({"development", "production"}))}),
        )


def _error(cls, status, kind):
    return cls(kind, MagicMock(status=status), {"error": {"type": kind}})


def _fake_es():
    indices: dict[str, dict] = {}

    def index(index, document, id=None, **_):
        documents = indices.setdefault(index.removesuffix("-write") + "-read", {})
        documents[id or str(len(documents))] = dict(document)

    def search(index, query, size, from_=0, **_):
        if index not in indices:
            raise _error(NotFoundError, 404, "index_not_found_exception")
        hits = [
            {"_source": document}
            for document in indices[index].values()
            if all(document.get(f) == v for clause in query["bool"]["filter"] for f, v in clause["term"].items())
        ]
        hits.sort(key=lambda hit: hit["_source"]["cluster_id"])
        return {"hits": {"hits": hits[from_ : from_ + size]}}

    es = MagicMock()
    es.index.side_effect = index
    es.search.side_effect = search
    return es


def _observe(es, tenant, environment, cluster_id):
    ElasticsearchObserverRepository(es, tenant, environment, "kafka-test").save_collection(
        "kafka", {"cluster_id": cluster_id, "brokers": [{"id": 1}], "topics": []}, {}
    )


def _client(es):
    app = create_app(
        settings=dataclasses.replace(settings(), store_backend="memory"), store_bundle=StoreBundle(InMemoryStore())
    )
    app.state.authenticator = TokenAuthenticator()
    app.state.console_repository = ElasticsearchConsoleRepository(es) if es else None
    return TestClient(app, raise_server_exceptions=False)


def _get(client, path=ROUTE, tenant="tenant-a", environment="development"):
    return client.get(path, headers={"Authorization": f"Bearer {tenant}", "X-DataObs-Environment": environment})


@pytest.fixture
def es():
    fake = _fake_es()
    _observe(fake, "tenant-a", "development", "dev-2")
    _observe(fake, "tenant-a", "development", "dev-1")
    _observe(fake, "tenant-a", "production", "prod-1")
    _observe(fake, "tenant-b", "development", "other-tenant")
    return fake


def test_persisted_clusters_are_listed_and_fetched(es):
    client = _client(es)
    body = _get(client).json()
    assert [item["id"] for item in body["items"]] == ["dev-1", "dev-2"]
    assert body["next_cursor"] is None
    detail = _get(client, f"{ROUTE}/dev-1")
    assert detail.status_code == 200
    assert detail.json()["id"] == detail.json()["cluster_id"] == "dev-1"
    assert detail.json()["broker_count"] == 1


def test_cursor_pages_through_clusters(es):
    client = _client(es)
    first = _get(client, f"{ROUTE}?limit=1").json()
    second = _get(client, f"{ROUTE}?limit=1&cursor={first['next_cursor']}").json()
    assert [first["items"][0]["id"], second["items"][0]["id"]] == ["dev-1", "dev-2"]
    assert second["next_cursor"] is None
    assert _get(client, f"{ROUTE}?cursor=10000").status_code == 400


def test_clusters_are_isolated_by_environment(es):
    client = _client(es)
    assert [item["id"] for item in _get(client, environment="production").json()["items"]] == ["prod-1"]
    assert _get(client, f"{ROUTE}/prod-1").status_code == 404
    assert _get(client, f"{ROUTE}/dev-1", environment="production").status_code == 404
    assert _get(client, environment="staging").status_code == 403


def test_clusters_are_isolated_by_tenant(es):
    client = _client(es)
    assert [item["id"] for item in _get(client, tenant="tenant-b").json()["items"]] == ["other-tenant"]
    assert _get(client, f"{ROUTE}/dev-1", tenant="tenant-b").status_code == 404
    assert _get(client, f"{ROUTE}/other-tenant").status_code == 404


def test_missing_index_is_reported_as_missing_projection_not_empty():
    client = _client(_fake_es())
    response = _get(client)
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None, "data_status": "missing_projection"}
    detail = _get(client, f"{ROUTE}/dev-1")
    assert detail.status_code == 404
    assert detail.json()["error"]["code"] == "kafka_projection_missing"
    assert detail.json()["error"]["details"] == {"data_status": "missing_projection"}


def test_existing_index_without_matches_is_observed_empty(es):
    client = _client(es)
    body = _get(client, tenant="tenant-b", environment="production").json()
    assert body == {"items": [], "next_cursor": None, "data_status": "observed"}
    assert _get(client, f"{ROUTE}/unknown", tenant="tenant-b").json()["error"]["message"] == "Kafka cluster not found"


@pytest.mark.parametrize(
    "failure",
    [_error(ApiError, 503, "search_phase_execution_exception"), _error(NotFoundError, 404, "resource_not_found")],
)
def test_elasticsearch_errors_do_not_read_as_empty(es, failure):
    es.search.side_effect = failure
    client = _client(es)
    assert _get(client).status_code == 500
    assert _get(client, f"{ROUTE}/dev-1").status_code == 500
    assert es.search.call_args.kwargs["allow_partial_search_results"] is False


def test_backend_without_projections_is_unavailable_not_empty():
    assert _get(_client(None)).status_code == 503


def test_authentication_is_still_required(es):
    assert _client(es).get(ROUTE).status_code == 401
