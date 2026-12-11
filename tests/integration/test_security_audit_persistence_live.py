"""Live Elasticsearch proof that a role-binding create is durably audited, redacted and tenant scoped.

Run against a disposable Elasticsearch 9.5.5 (security may be disabled)::

    DATAOBS_AUDIT_ES_URL=http://localhost:9200 RUN_INTEGRATION_TESTS=1 \
        pytest tests/integration/test_security_audit_persistence_live.py -s
"""

from __future__ import annotations

import os
import uuid
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(
    not os.getenv("DATAOBS_AUDIT_ES_URL"), reason="requires a live Elasticsearch (set DATAOBS_AUDIT_ES_URL)"
)

STREAM = "logs-dataobs.security-event-default"


def _principal(subject, tenant):
    from src.security.models import Principal, TenantAccess
    from src.security.permissions import Permission

    return Principal(
        subject=subject,
        issuer="https://identity.example.test",
        principal_type="user",
        permissions=frozenset({Permission.IAM_WRITE, Permission.IAM_READ}),
        tenant_access=frozenset({TenantAccess(tenant, frozenset({"prod"}))}),
    )


def _search(es, tenant, request_id=None):
    filters = [{"term": {"tenant_id": tenant}}]
    if request_id:
        filters.append({"term": {"request_id": request_id}})
    es.indices.refresh(index=STREAM)
    return es.search(index=STREAM, query={"bool": {"filter": filters}}, size=50)["hits"]["hits"]


def test_role_binding_create_persists_redacted_event_visible_only_to_its_tenant(monkeypatch):
    from elasticsearch import Elasticsearch
    from fastapi.testclient import TestClient

    from packages.elastic_store.registry import apply
    from src.api.app import create_app

    url = os.environ["DATAOBS_AUDIT_ES_URL"]
    es = Elasticsearch(url)
    apply(es)
    monkeypatch.setenv("DATAOBS_STORE_BACKEND", "elasticsearch")
    monkeypatch.setenv("ELASTICSEARCH_URL", url)
    suffix = uuid.uuid4().hex[:8]
    tenant_a, tenant_b = f"audit-a-{suffix}", f"audit-b-{suffix}"
    secret = f"s3cr3t-{suffix}"

    app = create_app()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = _principal(f"admin Bearer {secret}", tenant_a)
    client = TestClient(app)
    body = {
        "issuer": "https://identity.example.test",
        "principal_type": "user",
        "principal_id": f"user-{suffix}",
        "tenant_id": tenant_a,
        "environments": ["prod"],
        "roles": ["viewer"],
        "description": f"password={secret}",
    }
    response = client.post(
        "/api/v1/iam/role-bindings",
        json=body,
        headers={"X-DataObs-Tenant": tenant_a, "X-DataObs-Environment": "prod", "Idempotency-Key": suffix},
    )
    assert response.status_code == 201, response.text
    binding_id = response.json()["binding_id"]

    hits = [h["_source"] for h in _search(es, tenant_a) if h["_source"].get("binding_id") == binding_id]
    assert len(hits) == 1
    event = hits[0]
    assert event["event_action"] == "role_binding_created"
    assert event["event_outcome"] == "success"
    assert (event["tenant_id"], event["environment"]) == (tenant_a, "prod")
    assert secret not in str(event)
    assert "Bearer [REDACTED]" in event["principal_subject"]

    # Another tenant's scoped view contains nothing from tenant A, and a cross-tenant create is denied
    # without producing a tenant-A scoped event.
    assert _search(es, tenant_b) == []
    app.state.authenticator.authenticate.return_value = _principal("admin-b", tenant_b)
    denied = client.post(
        "/api/v1/iam/role-bindings",
        json=body,
        headers={"X-DataObs-Tenant": tenant_b, "X-DataObs-Environment": "prod", "Idempotency-Key": suffix + "x"},
    )
    assert denied.status_code == 403
    assert len([h for h in _search(es, tenant_a) if h["_source"].get("binding_id") == binding_id]) == 1
    assert _search(es, tenant_b) == []
