"""Cross-tenant isolation of OpenLineage ingestion and every read path that surfaces its projections.

Two principals, each authorised for exactly one tenant, drive ONE app whose deployment tenant is "default",
so the request tenant (resolved server-side from the principal) differs from the deployment tenant.
"""

import urllib.parse

import pytest
from fastapi.testclient import TestClient

from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from src.data_observability.openlineage import canonical_event_id, parse_openlineage_event
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles
from tests.test_data_observability import event, settings

ENV = "development"
TENANTS = {"token-a": "tenant-a", "token-b": "tenant-b", "token-default": "default"}
OUT_ID = "warehouse:analytics.orders"
IN_ID = "warehouse:raw.orders"


class TokenAuthenticator:
    def authenticate(self, token):
        tenant = TENANTS.get(token or "")
        if tenant is None:
            raise SecurityError("token_missing", "Valid authentication is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            f"user-{tenant}",
            "test:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(tenant, frozenset({ENV}))}),
        )


def headers(token):
    return {"Authorization": f"Bearer {token}", "X-DataObs-Environment": ENV}


def q(value):
    return urllib.parse.quote(value, safe=":/.")


def payload(event_id="shared-event-1", dataset="analytics.orders", facet_note="a"):
    body = event()
    body["eventId"] = event_id
    body["outputs"][0]["name"] = dataset
    body["outputs"][0]["facets"]["dataQualityMetrics"] = {"rowCount": 1200, "note": facet_note}
    return body


@pytest.fixture()
def app_and_bundle():
    bundle = StoreBundle(store=InMemoryStore())
    app = create_app(settings=settings(), store_bundle=bundle)
    app.state.authenticator = TokenAuthenticator()
    return TestClient(app, raise_server_exceptions=True), bundle


def ingest(client, token, body):
    return client.post("/api/v1/openlineage/events", json=body, headers=headers(token))


def get(client, token, path):
    return client.get(path, headers=headers(token))


def ids(items):
    return {i.get("asset_id") or i.get("id") for i in items}


def test_tenant_b_sees_no_tenant_a_assets_columns_runs_edges(app_and_bundle):
    client, _ = app_and_bundle
    assert ingest(client, "token-a", payload()).status_code == 202
    for path in (
        f"/api/data-observability/assets/{q(OUT_ID)}",
        f"/api/data-observability/assets/{q(IN_ID)}",
        "/api/v1/jobs/dbt/build_orders",
    ):
        assert get(client, "token-a", path).status_code == 200, path
        assert get(client, "token-b", path).status_code == 404, path
    listing_a = get(client, "token-a", "/api/data-observability/assets?limit=1000").json()
    listing_b = get(client, "token-b", "/api/data-observability/assets?limit=1000").json()
    assert OUT_ID in str(listing_a)
    assert OUT_ID not in str(listing_b) and IN_ID not in str(listing_b)
    runs_a = get(client, "token-a", "/api/data-observability/job-runs?limit=1000").json()
    runs_b = get(client, "token-b", "/api/data-observability/job-runs?limit=1000").json()
    assert str(runs_a).count("build_orders") > 0
    assert "build_orders" not in str(runs_b)
    run_id = runs_a["job_runs"][0]["job_run_id"]
    assert get(client, "token-a", f"/api/v1/runs/{run_id}").status_code == 200
    assert get(client, "token-b", f"/api/v1/runs/{run_id}").status_code == 404
    assert get(client, "token-b", f"/api/data-observability/assets/{q(OUT_ID)}").status_code == 404


def test_tenant_b_sees_no_tenant_a_lineage_and_column_lineage(app_and_bundle):
    client, _ = app_and_bundle
    assert ingest(client, "token-a", payload()).status_code == 202
    for path in (
        f"/api/v1/lineage/{q(OUT_ID)}/upstream",
        f"/api/v1/lineage/{q(IN_ID)}/downstream",
        f"/api/v1/lineage/{q(OUT_ID)}/impact",
        f"/api/v1/lineage/{q(OUT_ID)}/columns/amount/upstream",
        f"/api/data-observability/assets/{q(OUT_ID)}/lineage",
    ):
        mine = get(client, "token-a", path)
        theirs = get(client, "token-b", path)
        assert mine.status_code == 200, (path, mine.text)
        assert theirs.status_code in (200, 404), (path, theirs.status_code)
        if theirs.status_code == 200:
            body = theirs.json()
            assert not body.get("nodes") and not body.get("edges") and "job_" not in theirs.text, path
    assert IN_ID in get(client, "token-a", f"/api/v1/lineage/{q(OUT_ID)}/upstream").text


def test_same_event_id_and_dataset_name_do_not_dedup_or_overwrite(app_and_bundle):
    client, _ = app_and_bundle
    assert ingest(client, "token-a", payload(facet_note="from-a")).status_code == 202
    different = ingest(client, "token-b", payload(facet_note="from-b"))
    assert different.status_code == 202, different.text
    assert not different.json().get("deduplicated")
    a_asset = get(client, "token-a", f"/api/data-observability/assets/{q(OUT_ID)}").text
    b_asset = get(client, "token-b", f"/api/data-observability/assets/{q(OUT_ID)}").text
    assert "from-b" not in a_asset
    assert "from-b" in b_asset
    identical = ingest(client, "token-b", payload(event_id="shared-event-2", facet_note="from-a"))
    again = ingest(client, "token-a", payload(event_id="shared-event-2", facet_note="from-a"))
    assert identical.status_code == again.status_code == 202
    assert not identical.json().get("deduplicated") and not again.json().get("deduplicated")


def test_same_tenant_replay_still_deduplicates_and_conflicts(app_and_bundle):
    client, _ = app_and_bundle
    assert not ingest(client, "token-b", payload()).json().get("deduplicated")
    assert ingest(client, "token-b", payload()).json().get("deduplicated") is True
    assert ingest(client, "token-b", payload(facet_note="changed")).status_code == 409


def test_event_id_scoped_by_tenant_and_environment():
    body = payload()
    parsed = {
        (t, e): parse_openlineage_event(body, tenant_id=t, environment=e)
        for t in ("tenant-a", "tenant-b")
        for e in ("prod", "staging")
    }
    assert len({p["event_id"] for p in parsed.values()}) == 4
    assert len({p["content_fingerprint"] for p in parsed.values()}) == 4
    again = parse_openlineage_event(body, tenant_id="tenant-a", environment="prod")
    assert again["event_id"] == parsed[("tenant-a", "prod")]["event_id"]
    assert again["content_fingerprint"] == parsed[("tenant-a", "prod")]["content_fingerprint"]
    derived = {k: v for k, v in body.items() if k != "eventId"}
    assert canonical_event_id(derived, "tenant-a", "prod") != canonical_event_id(derived, "tenant-b", "prod")
    assert canonical_event_id(derived, "tenant-a", "prod") != canonical_event_id(derived, "tenant-a", "staging")


def test_deployment_tenant_uses_bundle_store(app_and_bundle):
    client, bundle = app_and_bundle
    bundle.store.upsert_dataobs_asset({"asset_id": "legacy:old.table", "name": "old.table", "tenant_id": "default"})
    assert get(client, "token-default", f"/api/data-observability/assets/{q('legacy:old.table')}").status_code == 200
    assert get(client, "token-a", f"/api/data-observability/assets/{q('legacy:old.table')}").status_code == 404
    assert ingest(client, "token-default", payload()).status_code == 202
    assert bundle.store.get_dataobs_asset(OUT_ID) is not None
    assert get(client, "token-b", f"/api/data-observability/assets/{q(OUT_ID)}").status_code == 404


def test_console_and_run_job_routes_scoped(app_and_bundle):
    client, _ = app_and_bundle
    assert ingest(client, "token-a", payload()).status_code == 202
    for path in ("/api/v1/jobs", "/api/v1/runs", "/api/data-observability/job-runs"):
        theirs = get(client, "token-b", path)
        assert theirs.status_code in (200, 404), (path, theirs.status_code)
        assert "build_orders" not in theirs.text and OUT_ID not in theirs.text, path


def test_legacy_graph_routes_scoped_to_request_tenant(app_and_bundle):
    client, bundle = app_and_bundle
    bundle.store.save_lineage_node({"node_id": "legacy-src", "node_type": "table"})
    bundle.store.save_lineage_node({"node_id": "legacy-dst", "node_type": "table"})
    bundle.store.save_lineage_edge({"source_node_id": "legacy-src", "target_node_id": "legacy-dst"})
    owner = get(client, "token-default", "/lineage/nodes").json()
    assert owner["count"] == 2
    assert get(client, "token-default", "/lineage/edges").json()["count"] == 1
    assert get(client, "token-default", "/lineage/impact/legacy-src").json()["count"] >= 1
    for token in ("token-a", "token-b"):
        assert get(client, token, "/lineage/nodes").json()["count"] == 0
        assert get(client, token, "/lineage/edges").json()["count"] == 0
        assert get(client, token, "/lineage/impact/legacy-src").json()["count"] == 0
