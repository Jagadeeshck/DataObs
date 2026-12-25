"""Asset IDs are `namespace:name`, so they can contain `/`; every `{asset_id}` lineage route must serve them.

Requests are percent-encoded the way the Console's `encodeURIComponent` does it. The server decodes `%2F` before
routing, so the route order is what keeps the suffixes (`/graph`, `/impact`, `/columns/...`) from being shadowed.
"""

from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from services.lineage_intelligence.elasticsearch_repository import ElasticsearchLineageRepository
from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from tests.lineage_intelligence.test_elasticsearch_edge_reads import FakeElasticsearch, TokenAuthenticator
from tests.test_data_observability import settings

NAMESPACE = "postgres://db:5432"
SOURCE = f"{NAMESPACE}:public.orders"
# A name ending like a route suffix.
TARGET = f"{NAMESPACE}:exports/impact"
TENANT = "default"
HEADERS = {"Authorization": f"Bearer {TENANT}", "X-DataObs-Environment": "prod"}


@pytest.fixture(scope="module")
def client():
    store, es = InMemoryStore(), FakeElasticsearch()
    app = create_app(settings=settings(), store_bundle=StoreBundle(store=store))
    app.state.authenticator = TokenAuthenticator()
    app.state.lineage_repository = ElasticsearchLineageRepository(es)  # type: ignore[arg-type]
    client = TestClient(app)
    columns = {
        name: {"inputFields": [{"namespace": NAMESPACE, "name": "public.orders", "field": "id"}]}
        for name in ("id", "impact", "graph")
    }
    event = {
        "eventId": "slash-ids",
        "eventType": "COMPLETE",
        "eventTime": "2026-07-08T00:05:00Z",
        "producer": "https://dataobs.example/openlineage/test",
        "run": {"runId": "r1"},
        "job": {"namespace": "dbt", "name": "build"},
        "inputs": [{"namespace": NAMESPACE, "name": "public.orders", "facets": {}}],
        "outputs": [
            {"namespace": NAMESPACE, "name": "exports/impact", "facets": {"columnLineage": {"fields": columns}}}
        ],
    }
    response = client.post("/api/v1/openlineage/events", json=event, headers=HEADERS)
    assert response.status_code == 202, response.text
    es.indices["dataobs-lineage-edges-v1-default"] = list(store._dataobs_edges.values())
    es.indices["dataobs-column-lineage-edges-v1"] = list(store._dataobs_column_edges.values())
    return client


def get(client, path):
    response = client.get(f"/api/v1/lineage{path}", headers=HEADERS)
    assert response.status_code == 200, (path, response.text)
    return response.json()


def encoded(asset_id):
    return quote(asset_id, safe="")


@pytest.mark.parametrize(
    "asset_id,suffix,direction",
    [
        (SOURCE, "", "both"),
        (SOURCE, "/graph", "both"),
        (SOURCE, "/impact", "downstream"),
        (TARGET, "/graph", "both"),
        (TARGET, "/impact", "downstream"),
    ],
)
def test_explorer_asset_routes_serve_ids_with_slashes(client, asset_id, suffix, direction):
    body = get(client, f"/assets/{encoded(asset_id)}{suffix}")
    assert body["root"] == {"asset_id": asset_id, "column": None}
    assert body["direction"] == direction
    assert bool(body["edges"]) is (asset_id == SOURCE or direction == "both")


@pytest.mark.parametrize(
    "column,suffix", [("id", ""), ("id", "/impact"), ("impact", ""), ("impact", "/impact"), ("graph", "")]
)
def test_explorer_column_routes_serve_ids_with_slashes(client, column, suffix):
    body = get(client, f"/assets/{encoded(TARGET)}/columns/{column}{suffix}")
    assert body["root"] == {"asset_id": TARGET, "column": column}
    assert {edge["level"] for edge in body["edges"]} == {"column"}


@pytest.mark.parametrize(
    "asset_id,suffix",
    [(TARGET, "/upstream"), (SOURCE, "/downstream"), (SOURCE, "/impact"), (TARGET, "/columns/id/upstream")],
)
def test_openlineage_routes_serve_ids_with_slashes(client, asset_id, suffix):
    body = get(client, f"/{encoded(asset_id)}{suffix}")
    assert body["asset_id"] == asset_id
    assert body["edges"]
    assert ("column" in body) is ("/columns/" in suffix)
