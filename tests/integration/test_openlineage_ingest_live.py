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
