"""Live Elasticsearch proof of OpenLineage ingest read-after-write, counts, dedup and tenant isolation.

Run against a disposable Elasticsearch 9.5.7::
    DATAOBS_OL_ES_URL=http://localhost:9200 [DATAOBS_OL_ES_USER=elastic DATAOBS_OL_ES_PASSWORD=...] \
        pytest tests/integration/test_openlineage_ingest_live.py -m integration
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import uuid
from unittest.mock import Mock

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("DATAOBS_OL_ES_URL"), reason="requires a live Elasticsearch (DATAOBS_OL_ES_URL)"),
]

_spec = importlib.util.spec_from_file_location(
    "openlineage_ingest_load",
    pathlib.Path(__file__).parents[2] / "scripts/performance/openlineage_ingest_load.py",
)
load = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load)


def _principal(tenant):
    from src.security.models import Principal, TenantAccess
    from src.security.permissions import Permission

    return Principal(
        subject=f"ol-live-{tenant}",
        issuer="https://identity.example.test",
        principal_type="user",
        permissions=frozenset({Permission.COLLECTION_INGEST}),
        tenant_access=frozenset({TenantAccess(tenant, frozenset({"prod"}))}),
    )


def _app(monkeypatch, tenant):
    from fastapi.testclient import TestClient

    from src.api.app import create_app

    monkeypatch.setenv("DATAOBS_ENV", "development")
    monkeypatch.setenv("DATAOBS_STORE_BACKEND", "elasticsearch")
    monkeypatch.setenv("ELASTICSEARCH_URL", os.environ["DATAOBS_OL_ES_URL"])
    monkeypatch.setenv("ELASTICSEARCH_USER", os.getenv("DATAOBS_OL_ES_USER", "elastic"))
    monkeypatch.setenv("ELASTICSEARCH_PASSWORD", os.getenv("DATAOBS_OL_ES_PASSWORD", ""))
    monkeypatch.setenv("ELASTICSEARCH_VERIFY_TLS", "false")
    monkeypatch.setenv("DATAOBS_TENANT_ID", tenant)  # DataObs projection store is bound to the process tenant
    app = create_app()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = _principal(tenant)
    return TestClient(app)


def _count(es, index, tenant, **extra):
    filters = [{"term": {"tenant_id": tenant}}] + [{"term": {k: v}} for k, v in extra.items()]
    return es.count(index=index, query={"bool": {"filter": filters}})["count"]


def test_ingest_read_after_write_counts_dedup_and_isolation(monkeypatch):
    from elasticsearch import Elasticsearch

    from packages.elastic_store.registry import apply

    url = os.environ["DATAOBS_OL_ES_URL"]
    password = os.getenv("DATAOBS_OL_ES_PASSWORD")
    es = Elasticsearch(url, basic_auth=(os.getenv("DATAOBS_OL_ES_USER", "elastic"), password) if password else None)
    apply(es)
    suffix = uuid.uuid4().hex[:8]
    tenant, other = f"olive-a-{suffix}", f"olive-b-{suffix}"
    client = _app(monkeypatch, tenant)
    headers = {"X-DataObs-Tenant": tenant, "X-DataObs-Environment": "prod"}
    events = []
    for pair in range(10):
        events.extend(load.make_events(pair, 20, "2026-07-08T00:05:00Z", namespace=f"oltest-{suffix}"))
    assert len(events) == 20
    for index, evt in enumerate(events, start=1):
        response = client.post("/api/v1/openlineage/events", json=evt, headers=headers)
        assert response.status_code == 202, response.text
        # No explicit refresh: the first search after each 202 must already see the projection.
        assert _count(es, "logs-dataobs.openlineage-default", tenant) == index
        assert _count(es, f"dataobs-assets-v1-{tenant}", tenant) >= 2
        assert _count(es, f"dataobs-job-runs-v1-{tenant}", tenant) >= 1
    expected = load.expected_counts(10, 20)
    es.indices.refresh(index="_all")
    assert _count(es, "logs-dataobs.openlineage-default", tenant) == expected["raw_events"]
    assert _count(es, f"dataobs-assets-v1-{tenant}", tenant) == expected["assets"]
    assert _count(es, f"dataobs-columns-v1-{tenant}", tenant) == expected["columns"]
    assert _count(es, f"dataobs-lineage-edges-v1-{tenant}", tenant) == expected["lineage_edges"]
    assert _count(es, "dataobs-column-lineage-edges-v1", tenant) == expected["column_edges"]

    replay = client.post("/api/v1/openlineage/events", json=events[0], headers=headers)
    assert replay.status_code == 202
    assert replay.json()["deduplicated"] is True
    assert _count(es, "logs-dataobs.openlineage-default", tenant) == expected["raw_events"]

    # A second tenant sees none of tenant A's data.
    _app(monkeypatch, other)
    assert _count(es, "logs-dataobs.openlineage-default", other) == 0
    assert (
        not es.indices.exists(index=f"dataobs-assets-v1-{other}")
        or _count(es, f"dataobs-assets-v1-{other}", other) == 0
    )


def test_two_tenants_one_app_are_isolated_live(monkeypatch):
    """Deployment tenant 'default'; tenants A and B are request tenants resolved from their principals."""
    import urllib.parse

    from elasticsearch import Elasticsearch
    from fastapi.testclient import TestClient

    from packages.elastic_store.registry import apply
    from src.api.app import create_app
    from src.security.errors import SecurityError
    from src.security.models import Principal, TenantAccess
    from src.security.roles import permissions_for_roles

    url = os.environ["DATAOBS_OL_ES_URL"]
    password = os.getenv("DATAOBS_OL_ES_PASSWORD")
    es = Elasticsearch(url, basic_auth=(os.getenv("DATAOBS_OL_ES_USER", "elastic"), password) if password else None)
    apply(es)
    suffix = uuid.uuid4().hex[:8]
    tenants = {"token-a": f"olive-a-{suffix}", "token-b": f"olive-b-{suffix}"}
    for key, value in {
        "DATAOBS_ENV": "development",
        "DATAOBS_STORE_BACKEND": "elasticsearch",
        "ELASTICSEARCH_URL": url,
        "ELASTICSEARCH_USER": os.getenv("DATAOBS_OL_ES_USER", "elastic"),
        "ELASTICSEARCH_PASSWORD": password or "",
        "ELASTICSEARCH_VERIFY_TLS": "false",
        "DATAOBS_TENANT_ID": "default",
    }.items():
        monkeypatch.setenv(key, value)

    class Auth:
        def authenticate(self, token):
            if token not in tenants:
                raise SecurityError("token_missing", "Valid authentication is required")
            roles = frozenset({"platform_admin"})
            return Principal(
                f"ol-live-{token}",
                "https://identity.example.test",
                "user",
                roles=roles,
                permissions=permissions_for_roles(roles),
                tenant_access=frozenset({TenantAccess(tenants[token], frozenset({"prod"}))}),
            )

    app = create_app()
    app.state.authenticator = Auth()
    client = TestClient(app)

    def headers(token):
        return {"Authorization": f"Bearer {token}", "X-DataObs-Environment": "prod"}

    event_id = f"shared-{suffix}"
    dataset = f"shared_{suffix}.orders"

    def body(note):
        return {
            "eventId": event_id,
            "eventType": "COMPLETE",
            "eventTime": "2026-07-08T00:05:00Z",
            "producer": "https://dataobs.example/openlineage/live-two-tenant",
            "run": {"runId": "r1"},
            "job": {"namespace": "dbt", "name": f"job_{suffix}"},
            "inputs": [{"namespace": "wh", "name": f"{dataset}_in", "facets": {}}],
            "outputs": [
                {
                    "namespace": "wh",
                    "name": dataset,
                    "facets": {
                        "schema": {"fields": [{"name": "c1", "type": "string"}]},
                        "dataQualityMetrics": {"rowCount": 1, "note": note},
                    },
                }
            ],
        }

    tenant_a, tenant_b = tenants["token-a"], tenants["token-b"]
    assert client.post("/api/v1/openlineage/events", json=body("from-a"), headers=headers("token-a")).status_code == 202
    es.indices.refresh(index="_all")
    asset = urllib.parse.quote(f"wh:{dataset}", safe=":/.")
    for path in (
        f"/api/data-observability/assets/{asset}",
        f"/api/v1/lineage/{asset}/upstream",
        "/api/data-observability/assets?limit=1000",
        "/api/data-observability/job-runs?limit=1000",
        f"/api/v1/lineage/{asset}/columns/c1/upstream",
    ):
        seen_by_b = client.get(path, headers=headers("token-b"))
        assert seen_by_b.status_code in (200, 404), (path, seen_by_b.text)
        assert f"job_{suffix}" not in seen_by_b.text and "from-a" not in seen_by_b.text, path
    own = client.get(f"/api/data-observability/assets/{asset}", headers=headers("token-a"))
    assert own.status_code == 200 and "from-a" in own.text
    # Same eventId and dataset name from B: accepted, not deduplicated, and A's asset is untouched.
    other = client.post("/api/v1/openlineage/events", json=body("from-b"), headers=headers("token-b"))
    assert other.status_code == 202 and other.json()["deduplicated"] is False
    es.indices.refresh(index="_all")
    assert "from-b" not in client.get(f"/api/data-observability/assets/{asset}", headers=headers("token-a")).text
    assert "from-b" in client.get(f"/api/data-observability/assets/{asset}", headers=headers("token-b")).text
    for tenant in (tenant_a, tenant_b):
        assert _count(es, f"dataobs-assets-v1-{tenant}", tenant) == 2
        assert _count(es, f"dataobs-job-runs-v1-{tenant}", tenant) == 1
        assert _count(es, f"dataobs-lineage-edges-v1-{tenant}", tenant) == 1
        assert _count(es, "logs-dataobs.openlineage-default", tenant) == 1


def test_lineage_explorer_reads_the_ingested_edges_live(monkeypatch):
    """Proves the real mappings accept the sort and the `.keyword` filters the lineage repository uses."""
    from dataclasses import replace

    from elasticsearch import Elasticsearch

    from packages.elastic_store.registry import apply
    from src.security.roles import permissions_for_roles

    password = os.getenv("DATAOBS_OL_ES_PASSWORD")
    es = Elasticsearch(
        os.environ["DATAOBS_OL_ES_URL"],
        basic_auth=(os.getenv("DATAOBS_OL_ES_USER", "elastic"), password) if password else None,
    )
    apply(es)
    suffix = uuid.uuid4().hex[:8]
    tenant = f"olive-l-{suffix}"
    client = _app(monkeypatch, tenant)
    roles = frozenset({"platform_admin"})  # reading lineage needs more than the ingest permission
    client.app.state.authenticator.authenticate.return_value = replace(
        _principal(tenant), roles=roles, permissions=permissions_for_roles(roles)
    )
    headers = {"X-DataObs-Tenant": tenant, "X-DataObs-Environment": "prod"}
    a, b, c = (f"ln{suffix}:{name}" for name in "abc")
    run_id = str(uuid.uuid4())

    def get(path, **kwargs):
        response = client.get(f"/api/v1/lineage{path}", headers=headers, **kwargs)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    empty_paths = (f"/assets/{a}/graph", f"/assets/{a}/columns/id", "/jobs/none", f"/runs/{run_id}")
    for path in empty_paths:  # nothing ingested: the tenant indices do not exist yet
        assert get(path)["data_status"] == "missing", path

    def dataset(asset_id, facets=None):
        namespace, name = asset_id.split(":")
        return {"namespace": namespace, "name": name, "facets": facets or {}}

    for source, target in ((a, b), (b, c)):
        namespace, name = source.split(":")
        columns = {"fields": {"id": {"inputFields": [{"namespace": namespace, "name": name, "field": "id"}]}}}
        event = {
            "eventId": str(uuid.uuid4()),
            "eventType": "COMPLETE",
            "eventTime": "2026-07-08T00:05:00Z",
            "producer": "https://dataobs.example/openlineage/live-lineage-read",
            "run": {"runId": run_id},
            "job": {"namespace": "dbt", "name": f"job_{name}_{suffix}"},
            "inputs": [dataset(source)],
            "outputs": [dataset(target, {"columnLineage": columns})],
        }
        response = client.post("/api/v1/openlineage/events", json=event, headers=headers)
        assert response.status_code == 202, response.text

    graph = get(f"/assets/{a}/graph?depth=2")
    assert {(e["source_asset_id"], e["target_asset_id"]) for e in graph["edges"]} == {(a, b), (b, c)}
    assert graph["data_status"] == "available" and graph["warnings"]
    assert len(get(f"/assets/{a}/graph?depth=1")["edges"]) == 1
    assert get("/path", params={"source_asset_id": a, "target_asset_id": c})["paths"] == [[a, b, c]]
    assert {e["level"] for e in get(f"/assets/{a}/columns/id")["edges"]} == {"column"}
    assert len(get(f"/jobs/{graph['edges'][0]['job_id']}")["edges"]) == 1
    assert len(get(f"/runs/{run_id}")["edges"]) == 2

    created = client.post(
        "/api/v1/lineage/impact-analyses",
        json={"root_asset_id": a},
        headers={**headers, "Idempotency-Key": f"live-{suffix}"},
    )
    assert created.status_code == 201, created.text
    assert [item["asset_id"] for item in created.json()["affected_assets"]] == [b, c]
    es.indices.refresh(index="logs-dataobs.lineage-impact-evaluation-*")  # the write does not wait for refresh
    stored = get(f"/impact-analyses/{created.json()['analysis_id']}")
    assert stored == {**created.json(), "tenant_id": tenant, "environment": "prod"}
