"""Route probes, run against the real API in-process (no containers) and against doubles that break one thing each."""

import dataclasses
import json
from pathlib import Path
from urllib.parse import unquote

import jsonschema
import pytest
import requests
import yaml
from fastapi.testclient import TestClient

from scripts.demo import report
from scripts.demo.lib import results
from scripts.demo.lib.dataobs_client import Client
from scripts.demo.verify import routes
from services.lineage_intelligence.elasticsearch_repository import ElasticsearchLineageRepository
from services.product_query import ElasticsearchConsoleRepository
from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from src.config.settings import TenantSettings
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles
from tests.lineage_intelligence.test_elasticsearch_edge_reads import FakeElasticsearch
from tests.stream_360.test_kafka_cluster_read_path import _fake_es, _observe
from tests.test_data_observability import settings

ROOT = Path(__file__).parents[2]
TENANT = "acme-retail"
ENVIRONMENTS = ("development", routes.STAGING)
AUTH = {"Authorization": f"Bearer {TENANT}"}  # the test authenticator ignores the value


class Authenticator:
    def authenticate(self, token):
        roles = frozenset({"platform_admin"})
        return Principal(
            "demo",
            "test:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(TENANT, frozenset(ENVIRONMENTS))}),
        )


class AppSession:
    """requests-shaped adapter over the real app. Explorer routes read the edges ingest wrote, as in Elasticsearch."""

    def __init__(self, kafka_items=()):
        self.store, self.es = InMemoryStore(), FakeElasticsearch()
        app_settings = dataclasses.replace(settings(), tenant=TenantSettings(TENANT))
        app = create_app(settings=app_settings, store_bundle=StoreBundle(store=self.store))
        app.state.authenticator = Authenticator()
        app.state.lineage_repository = ElasticsearchLineageRepository(self.es)  # type: ignore[arg-type]
        kafka_es = _fake_es()  # the observer's persisted cluster projection, which /api/v1/kafka/clusters reads
        for item in kafka_items:
            _observe(kafka_es, item["tenant_id"], ENVIRONMENTS[0], item["id"])
        app.state.console_repository = ElasticsearchConsoleRepository(kafka_es)
        self.http = TestClient(app)

    def get(self, url, headers=None, timeout=None):
        return self.http.get(url, headers={**headers, **AUTH})

    def post(self, url, json=None, headers=None, timeout=None, auth=None):
        if "/_search" in url:  # the observer's cluster documents
            return Response({"hits": {"total": {"value": 1}, "hits": []}})
        response = self.http.post(url, json=json, headers={**headers, **AUTH})
        self.es.indices[f"dataobs-lineage-edges-v1-{TENANT}"] = list(getattr(self.store, "_dataobs_edges", {}).values())
        self.es.indices["dataobs-column-lineage-edges-v1"] = list(
            getattr(self.store, "_dataobs_column_edges", {}).values()
        )
        return response


class Response:
    status_code = 200

    def __init__(self, body):
        self.body, self.text = body, json.dumps(body)

    def json(self):
        return self.body


def clients(session):
    return [Client("", "", session=session, environment=environment) for environment in ENVIRONMENTS]


def seed_pipeline_edge(session):
    """What scripts/demo/pipeline/ingest.py posts for the orders table."""
    event = {
        "eventType": "COMPLETE",
        "eventTime": "2026-07-08T00:05:00Z",
        "producer": "https://dataobs.example/test",
        "run": {"runId": "r1"},
        "job": {"namespace": "dataobs-demo", "name": "orders-ingest"},
        "inputs": [{"namespace": routes.PG_NS, "name": "orders", "facets": {}}],
        "outputs": [{"namespace": routes.KAFKA_NS, "name": "orders.raw", "facets": {}}],
    }
    assert clients(session)[0].post_api("/api/v1/openlineage/events", event).ok


def run(session, console=None):
    client, other = clients(session)
    out = routes.run_route_probes(client, other, console, deadline_s=0, sleep=lambda s: None)
    return {p["id"]: p for p in out}


LINEAGE_IDS = ("LP-GRAPH", "LP-IMPACT", "LP-SLASH-GRAPH", "LP-SLASH-IMPACT", "LP-ANALYSIS-POST", "LP-ANALYSIS-GET")
ENV_IDS = tuple(route[0] for route in routes.ISOLATION_ROUTES)


def test_probes_pass_against_the_real_routes_with_data():
    cluster = {"id": routes.KAFKA_CLUSTER_NAMES[0], "tenant_id": TENANT}
    session = AppSession(kafka_items=[cluster])
    seed_pipeline_edge(session)
    out = run(session, {routes.CONSOLE_LINEAGE_KEY: {"ok": True, "reason": "rendered content"}})
    assert {i: (p["result"], p["note"]) for i, p in out.items() if p["result"] != "pass"} == {}
    assert set(out) == {*LINEAGE_IDS, *ENV_IDS, "KP-CLUSTERS", "LP-CONSOLE"}


def test_probes_fail_when_the_product_returns_nothing():
    session = AppSession()  # no pipeline edge, empty Kafka list
    out = run(session)
    for probe_id in LINEAGE_IDS[:5]:
        assert out[probe_id]["result"] == "fail", out[probe_id]
    assert out["LP-ANALYSIS-GET"]["result"] == "fail"  # stored, but it lists no downstream asset
    assert out["KP-CLUSTERS"]["result"] == "fail"
    assert "observer documents in dataobs-kafka-clusters-v1: 1" in out["KP-CLUSTERS"]["note"]
    assert out["LP-CONSOLE"]["result"] == "not_determined"


def test_another_tenants_cluster_is_not_the_positive_control():
    session = AppSession(kafka_items=[{"id": routes.KAFKA_CLUSTER_NAMES[0], "tenant_id": "northstar"}])
    assert run(session)["KP-CLUSTERS"]["result"] == "fail"


def test_isolation_fails_when_one_environment_reads_the_other():
    class Ignoring(AppSession):
        """A product that ignores the request environment on one route."""

        def get(self, url, headers=None, timeout=None):
            if "/downstream" in url:
                url = url.replace(f"environment={routes.STAGING}", "environment=development")
                headers = {**headers, "X-DataObs-Environment": "development"}
            return super().get(url, headers, timeout)

    out = run(Ignoring())
    assert out["LP-ENV-DOWNSTREAM"]["result"] == "fail"
    assert "staging returned development data" in out["LP-ENV-DOWNSTREAM"]["note"]
    assert out["LP-ENV-UPSTREAM"]["result"] == "pass"


def test_isolation_is_not_determined_when_the_second_environment_cannot_ingest():
    class Down(AppSession):
        def post(self, url, json=None, headers=None, timeout=None, auth=None):
            if headers and headers.get("X-DataObs-Environment") == routes.STAGING:
                raise requests.ConnectionError("refused")
            return super().post(url, json, headers, timeout, auth)

    out = run(Down())
    assert {out[i]["result"] for i in ENV_IDS} == {"not_determined"}


@pytest.mark.parametrize("ok, expected", [(True, "pass"), (False, "fail")])
def test_console_probe_follows_the_playwright_result(ok, expected):
    assert routes.console_probe({routes.CONSOLE_LINEAGE_KEY: {"ok": ok, "reason": "r"}})[0]["result"] == expected


def test_probe_constants_match_pipeline_compose_and_console_spec():
    common = (ROOT / "scripts/demo/pipeline/common.py").read_text()
    assert f'PG_NS = "{routes.PG_NS}"' in common and f'KAFKA_NS = "{routes.KAFKA_NS}"' in common
    compose = yaml.safe_load((ROOT / "docker-compose.demo-pipeline.yml").read_text())
    assert compose["x-kafka"]["environment"]["KAFKA_KRAFT_CLUSTER_ID"] == routes.KAFKA_CLUSTER_NAMES[0]
    staging = compose["services"]["api-staging"]
    assert staging["environment"]["DATAOBS_DEVELOPMENT_ENVIRONMENT"] == routes.STAGING
    assert staging["environment"]["DATAOBS_DEVELOPMENT_TENANT_ID"] == TENANT
    assert staging["ports"] == ["127.0.0.1:8082:8080"]
    spec = (ROOT / "ui/dataobs-console/e2e-demo/console-demo.demo.ts").read_text()
    for value in (routes.CONSOLE_LINEAGE_KEY, routes.ROOT_ASSET, routes.DOWNSTREAM_ASSET):
        assert f'"{value}"' in spec
    assert "/" in unquote(routes.ROOT_ASSET)


def test_probe_results_reach_results_and_report_without_changing_classification_counts():
    probes = [{"id": "KP-CLUSTERS", "title": "t", "result": "fail", "note": "n"}]
    meta = {"run_id": "r", "profile": "reduced", "mode": "local", "commit_sha": "a" * 40, "branch": "b"}
    meta |= {"started_at": "t0", "finished_at": "t1", "tenants": [TENANT]}
    isolation = {"checked_surfaces": 0, "northstar_leaks": 0, "result": "skipped"}
    doc = results.build(meta, [], [], isolation, {"screenshots_dir": "s", "logs_dir": "l"}, product_probes=probes)
    jsonschema.validate(doc, json.loads((ROOT / "scripts/demo/schema/results.schema.json").read_text()))
    assert sum(doc["summary"]["signals"].values()) == 0 and doc["gaps"] == []
    assert "| KP-CLUSTERS | t | fail | n |" in report.build_report(doc)
