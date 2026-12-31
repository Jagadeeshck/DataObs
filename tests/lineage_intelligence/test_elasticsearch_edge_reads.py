"""The lineage explorer API must read the edge indices OpenLineage ingest writes.

Events go through the real ingest service; a fake Elasticsearch serves the resulting edge documents with
`term` semantics and `NotFoundError` for indices that were never written.
"""

import fnmatch
import re
import uuid
from unittest.mock import Mock

import pytest
from elasticsearch import ConnectionError as ESConnectionError
from elasticsearch import NotFoundError
from fastapi.testclient import TestClient

from packages.elastic_store import registry
from packages.elastic_store.manifest import migrations
from services.lineage_intelligence.elasticsearch_repository import ElasticsearchLineageRepository
from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from src.data_observability.service import DataObservabilityService
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles
from tests.test_data_observability import settings

ENVIRONMENTS = ("prod", "eu-prod", "prod-eu")
RUN_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
STALENESS = "edge staleness is not evaluated"


def _matches(index: str, doc: dict, query: dict) -> bool:
    kind, body = next(iter(query.items()))
    if kind == "bool":
        should = body.get("should", [])
        return all(_matches(index, doc, q) for q in body.get("filter", [])) and (
            not should or any(_matches(index, doc, q) for q in should)
        )
    field, expected = next(iter(body.items()))
    if kind == "terms":
        return doc.get(field) in expected
    if kind == "range":
        return str(doc.get(field, "")) <= expected["lte"]
    if field.endswith(".keyword"):
        return doc.get(field.removesuffix(".keyword")) == expected
    # On the edge indices `environment` is dynamically mapped text, so a term on it matches single tokens.
    if field == "environment" and "lineage-edges" in index:
        return expected in re.split(r"[^a-z0-9]+", str(doc.get(field, "")))
    return field in doc and doc[field] == expected


class FakeElasticsearch:
    def __init__(self) -> None:
        self.indices: dict[str, list[dict]] = {}

    def create(self, *, index, id, document):
        self.indices.setdefault(index, []).append(dict(document))

    def search(self, *, index, query, size=10, sort=None, timeout=None):
        names = fnmatch.filter(self.indices, index)
        if not names and "*" not in index:
            raise NotFoundError("index_not_found_exception", meta=None, body={})  # type: ignore[arg-type]
        hits = [doc for name in names for doc in self.indices[name] if _matches(name, doc, query)]
        return {"hits": {"hits": [{"_source": doc} for doc in hits[:size]]}}


def ingest(es: FakeElasticsearch, tenant: str, environment: str, inputs, outputs, job="build", column_of=None):
    store = InMemoryStore()

    def dataset(name):
        return {"namespace": "wh", "name": name, "facets": {}}

    body = {
        "eventId": str(uuid.uuid4()),
        "eventType": "COMPLETE",
        "eventTime": "2026-07-08T00:05:00Z",
        "producer": "https://dataobs.example/openlineage/test",
        "run": {"runId": RUN_ID},
        "job": {"namespace": "dbt", "name": job},
        "inputs": [dataset(name) for name in inputs],
        "outputs": [dataset(name) for name in outputs],
    }
    if column_of:
        source, source_column, target_column = column_of
        body["outputs"][0]["facets"]["columnLineage"] = {
            "fields": {target_column: {"inputFields": [{"namespace": "wh", "name": source, "field": source_column}]}}
        }
    DataObservabilityService(store, tenant_id=tenant, environment=environment).ingest_openlineage_event(body)
    es.indices.setdefault(f"dataobs-job-runs-v1-{tenant}", []).extend(
        {**run, "tenant_id": tenant} for run in store._dataobs_job_runs.values()  # the ES store stamps tenant_id
    )
    es.indices.setdefault(f"dataobs-lineage-edges-v1-{tenant}", []).extend(store._dataobs_edges.values())
    if store._dataobs_column_edges:
        es.indices.setdefault("dataobs-column-lineage-edges-v1", []).extend(store._dataobs_column_edges.values())


class TokenAuthenticator:
    def authenticate(self, token):
        roles = frozenset({"platform_admin"})
        return Principal(
            f"user-{token}",
            "test:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(token, frozenset(ENVIRONMENTS))}),
        )


@pytest.fixture()
def es():
    return FakeElasticsearch()


@pytest.fixture()
def api(es):
    app = create_app(settings=settings(), store_bundle=StoreBundle(store=InMemoryStore()))
    app.state.authenticator = TokenAuthenticator()
    app.state.lineage_repository = ElasticsearchLineageRepository(es)  # type: ignore[arg-type]
    client = TestClient(app)

    def call(path, tenant="tenant-a", environment="prod", method="get", **kwargs):
        headers = {"Authorization": f"Bearer {tenant}", "X-DataObs-Environment": environment}
        headers.update(kwargs.pop("headers", {}))
        response = client.request(method, f"/api/v1/lineage{path}", headers=headers, **kwargs)
        assert response.status_code in (200, 201), response.text
        return response.json()

    return call


def pairs(body):
    return {(edge["source_asset_id"], edge["target_asset_id"]) for edge in body["edges"]}


def test_graph_and_impact_return_ingested_edges_without_claiming_freshness(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["b"])
    body = api("/assets/wh:a/graph")  # include_stale defaults to false
    assert pairs(body) == {("wh:a", "wh:b")}
    assert body["data_status"] == "available"
    assert body["edges"][0]["relationship_type"] == "direct"  # OpenLineage-declared
    assert body["edges"][0]["level"] == "dataset"
    assert any(STALENESS in warning for warning in body["warnings"])
    assert {node["asset_id"] for node in api("/assets/wh:a/impact")["nodes"]} == {"wh:a", "wh:b"}


def test_depth_and_path_over_two_hops(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["b"], job="one")
    ingest(es, "tenant-a", "prod", ["b"], ["c"], job="two")
    assert pairs(api("/assets/wh:a/graph?depth=1")) == {("wh:a", "wh:b")}
    assert pairs(api("/assets/wh:a/graph?depth=2")) == {("wh:a", "wh:b"), ("wh:b", "wh:c")}
    path = api("/path?source_asset_id=wh:a&target_asset_id=wh:c")
    assert path["paths"] == [["wh:a", "wh:b", "wh:c"]]


def test_environments_sharing_tokens_stay_separate(es, api):
    for environment in ENVIRONMENTS:
        ingest(es, "tenant-a", environment, ["a"], [f"out_{environment}"])
    for environment in ENVIRONMENTS:
        body = api("/assets/wh:a/graph", environment=environment)
        assert pairs(body) == {("wh:a", f"wh:out_{environment}")}


def test_tenants_stay_separate_including_the_shared_column_index(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["secret"], column_of=("a", "id", "id"))
    ingest(es, "tenant-b", "prod", ["a"], ["mine"], column_of=("a", "id", "id"))
    for path in ("/assets/wh:a/graph", "/assets/wh:a/columns/id"):
        assert pairs(api(path, tenant="tenant-b")) == {("wh:a", "wh:mine")}


@pytest.mark.parametrize("tenant", ["*", "tenant-a,tenant-b", "te?nt", "a:b", "a/b", "a b", "", "../x"])
def test_tenant_id_cannot_widen_the_index_name(es, tenant):
    with pytest.raises(ValueError):
        ElasticsearchLineageRepository(es).list_adjacent_edges(tenant, "prod", ("wh:a",), "both")  # type: ignore[arg-type]


def test_tenant_without_ingest_reports_missing(es, api):
    for path in ("/assets/wh:a/graph", "/assets/wh:a/columns/id", "/jobs/none", f"/runs/{RUN_ID}"):
        body = api(path)
        assert body["edges"] == [] and body["data_status"] == "missing", path
        assert not any(STALENESS in warning for warning in body["warnings"]), path


def test_job_and_run_routes_return_the_edge(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["b"])
    edge = api("/assets/wh:a/graph")["edges"][0]
    # RUN_ID is the producer's hyphenated run.runId; edge["run_id"] is DataObs's canonical ID.
    for path in (f"/jobs/{edge['job_id']}", f"/runs/{RUN_ID}", f"/runs/{edge['run_id']}"):
        body = api(path)
        assert pairs(body) == {("wh:a", "wh:b")} and body["data_status"] == "available", path
        assert any(STALENESS in warning for warning in body["warnings"]), path


def test_column_route_returns_column_level_edges(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["b"], column_of=("a", "customer", "customer_id"))
    edge = api("/assets/wh:a/columns/customer")["edges"][0]
    assert (edge["level"], edge["source_column"], edge["target_column"]) == ("column", "customer", "customer_id")
    repository = ElasticsearchLineageRepository(es)  # type: ignore[arg-type]
    assert repository.get_edge("tenant-a", "prod", edge["edge_id"]).level == "column"  # type: ignore[union-attr]


def test_impact_analysis_lists_the_downstream_asset_and_can_be_read_back(es, api):
    ingest(es, "tenant-a", "prod", ["a"], ["b"])
    created = api(
        "/impact-analyses", method="post", json={"root_asset_id": "wh:a"}, headers={"Idempotency-Key": "test-1"}
    )
    assert [item["asset_id"] for item in created["affected_assets"]] == ["wh:b"]
    stored = api(f"/impact-analyses/{created['analysis_id']}")
    assert stored == {**created, "tenant_id": "tenant-a", "environment": "prod"}


def test_stored_impact_evaluation_fits_the_installed_data_stream_mapping(es, api):
    """The data stream is dynamic:strict; the last migration to declare its contract wins on install."""
    ingest(es, "tenant-a", "prod", ["a"], ["b"])
    api("/impact-analyses", method="post", json={"root_asset_id": "wh:a"}, headers={"Idempotency-Key": "test-2"})
    (document,) = es.indices["logs-dataobs.lineage-impact-evaluation-default"]
    mapped: dict = {}
    for migration in migrations():
        contracts = migration.operations.get("data_stream_contracts", {})
        if contract := contracts.get("logs-dataobs.lineage-impact-evaluation-*"):
            mapped = contract["properties"]
    assert set(document) <= set(mapped), sorted(set(document) - set(mapped))
    assert set(document["root_entity"]) <= set(mapped["root_entity"]["properties"])
    assert "@timestamp" in document  # required by every data stream
    for field, value in document.items():
        if mapped[field].get("type") == "flattened":  # objects only, not strings or nested arrays
            values = value if isinstance(value, list) else [value]
            assert all(isinstance(item, dict) for item in values), field


@pytest.mark.parametrize("exists", [True, False])
def test_migration_rolls_over_only_an_existing_impact_evaluation_stream(exists):
    client = Mock()
    client.indices.exists.return_value = exists
    registry._rollover_data_stream(client, "logs-dataobs.lineage-impact-evaluation-default")
    assert client.indices.rollover.call_count == int(exists)


def test_elasticsearch_failure_is_not_reported_as_empty(es):
    def fail(**_):
        raise ESConnectionError("unavailable")

    es.search = fail
    with pytest.raises(ESConnectionError):
        ElasticsearchLineageRepository(es).list_adjacent_edges("tenant-a", "prod", ("wh:a",), "both")  # type: ignore[arg-type]


def test_multi_environment_principal_must_select_an_environment_header(es):
    """The Console lineage client sends X-DataObs-Environment because this principal has several environments."""
    ingest(es, "tenant-a", "prod", ["a"], ["b"])
    app = create_app(settings=settings(), store_bundle=StoreBundle(store=InMemoryStore()))
    app.state.authenticator = TokenAuthenticator()
    app.state.lineage_repository = ElasticsearchLineageRepository(es)  # type: ignore[arg-type]
    client = TestClient(app)
    url = "/api/v1/lineage/assets/wh:a/graph"
    tenant = "tenant-a"
    auth = {"Authorization": f"Bearer {tenant}"}
    missing = client.get(url, headers=auth)
    assert missing.status_code >= 400 and "environment_selection_required" in missing.text
    for selected in (
        client.get(url, headers={**auth, "X-DataObs-Environment": "prod"}),
        client.get(f"{url}?environment=prod", headers=auth),  # the API also accepts the query selector
    ):
        assert selected.status_code == 200 and pairs(selected.json()) == {("wh:a", "wh:b")}
