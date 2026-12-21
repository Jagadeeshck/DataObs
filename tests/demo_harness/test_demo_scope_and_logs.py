"""Harness-defect fixes for run 50469502793: explicit scope, 422 handling, scope controls, log retention, OTel, quality."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

from scripts.demo.faults.injectors import F07, Env
from scripts.demo.lib import collect_logs
from scripts.demo.lib.classify import NOT_DETERMINED, Observation, Probe, classify_signal
from scripts.demo.lib.dataobs_client import Client
from scripts.demo.verify.faults import run_fault
from scripts.demo.verify.signals import load_matrix, verify_scope_controls, verify_signal

ROOT = Path(__file__).parents[2]
MATRIX = load_matrix()
JOB_BODY = {"items": [{"id": "dataobs-demo/orders-ingest", "name": "orders-ingest", "state": "measured", "runs": 3}]}


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class Session:
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def get(self, url, timeout=None, headers=None):
        self.calls.append((url, headers or {}))
        return self.handler(url, headers or {})


def test_every_probe_carries_tenant_and_environment():
    session = Session(lambda u, h: Resp(200, {}))
    Client("http://api", "http://es", session=session).get_api("/api/v1/jobs")
    Client("http://api", "http://es", session=session).get_api("/api/v1/kafka/clusters?limit=5")
    (url1, h1), (url2, h2) = session.calls
    assert url1.endswith("/api/v1/jobs?environment=development")
    assert url2.endswith("?limit=5&environment=development")
    assert h1 == h2 == {"X-DataObs-Tenant": "acme-retail", "X-DataObs-Environment": "development"}


def test_matrix_api_paths_are_real_get_routes_with_satisfiable_params():
    paths = json.loads((ROOT / "openapi.json").read_text())["paths"]
    platform = {"health", "components", "workers", "diagnostics"}  # sections of GET /api/v1/platform/{section}
    for spec in MATRIX["signals"]:
        for template in spec["api_paths"]:
            key = re.sub(r"\{[^}]+\}", "{x}", template)
            hit = [p for p in paths if re.sub(r"\{[^}]+\}", "{x}", p) == key]
            if not hit and template.startswith("/api/v1/platform/"):
                assert template.rsplit("/", 1)[1] in platform
                continue
            assert hit and "get" in paths[hit[0]], f"{spec['id']}: {template} is not a GET route"
            required = {
                x["name"]
                for x in paths[hit[0]]["get"].get("parameters", [])
                if x.get("required") and x["in"] == "query"
            }
            assert required <= {"environment"}, f"{spec['id']}: {template} needs {required}"


def test_http_422_is_not_determined_never_a_product_gap():
    obs = Observation(api=[Probe("api", "/api/v1/jobs", False, "http 422", status=422, state="unavailable")])
    out = classify_signal(obs, ["orders"])
    assert out["classification"] == NOT_DETERMINED and "no product conclusion" in out["reason"]
    # a 404 or 500 is the product answering and stays a finding
    for status in (404, 500):
        obs = Observation(api=[Probe("api", "/x", False, f"http {status}", status=status, state="unavailable")])
        assert classify_signal(obs, ["orders"])["classification"] != NOT_DETERMINED


def test_failed_scope_control_turns_empty_into_not_determined_but_not_a_hit():
    empty = Observation(api=[Probe("api", "/api/v1/jobs", True, "{}", status=200, payload={"items": []})])
    out = classify_signal(empty, ["orders-ingest"], failed_scope_controls=["SC-jobs"])
    assert out["classification"] == NOT_DETERMINED and "SC-jobs" in out["reason"]
    hit = Observation(api=[Probe("api", "/api/v1/jobs", True, "{}", status=200, payload=JOB_BODY)])
    assert (
        classify_signal(hit, ["orders-ingest"], metric_fields=["runs"], failed_scope_controls=["SC-jobs"])[
            "classification"
        ]
        == "Captured"
    )


def test_verify_signal_uses_control_result_by_path_prefix():
    spec = next(s for s in MATRIX["signals"] if "/api/v1/jobs" in s["api_paths"])
    client = Client("http://api", "http://es", session=Session(lambda u, h: Resp(200, {"items": []})))
    client.es_probe = lambda index, tenant="acme-retail": Probe("es_query", index, True, doc_count=0)
    failed = [{"id": "SC-jobs", "result": "fail", "covers": ["/api/v1/jobs"]}]
    assert verify_signal(client, spec, {}, None, failed)["classification"] == NOT_DETERMINED
    assert verify_signal(client, spec, {}, None, [])["classification"] != NOT_DETERMINED


def test_scope_controls_positive_negative_and_failure():
    def handler(url, headers):
        if "scope-control-absent-env" in url:
            return Resp(200, {"items": []})
        return Resp(200, JOB_BODY if "/api/v1/jobs" in url else {"items": []})

    client = Client("http://api", "http://es", session=Session(handler))
    matrix = {
        "scope_controls": [
            {"id": "SC-jobs", "path": "/api/v1/jobs", "terms": ["orders-ingest"], "covers": ["/api/v1/jobs"]},
            {"id": "SC-runs", "path": "/api/v1/runs", "terms": ["orders-ingest"], "covers": ["/api/v1/runs"]},
            {"id": "SC-incidents", "path": "/api/v1/incidents", "terms": [], "covers": ["/api/v1/incidents"]},
        ]
    }
    out = {c["id"]: c for c in verify_scope_controls(client, matrix, deadline_s=0, sleep=lambda s: None)}
    assert out["SC-jobs"]["result"] == "pass" and out["SC-jobs"]["negative_control"] == "enforced"
    assert out["SC-runs"]["result"] == "fail"  # same probe, harness-created data not returned
    assert out["SC-incidents"]["kind"] == "scope_accepted_only" and out["SC-incidents"]["result"] == "pass"
    assert out["SC-jobs"]["tenant"] == "acme-retail" and out["SC-jobs"]["environment"] == "development"


def test_scope_control_flags_environment_not_enforced():
    client = Client("http://api", "http://es", session=Session(lambda u, h: Resp(200, JOB_BODY)))
    matrix = {"scope_controls": [{"id": "SC-jobs", "path": "/api/v1/jobs", "terms": ["orders-ingest"], "covers": []}]}
    (c,) = verify_scope_controls(client, matrix, deadline_s=0, sleep=lambda s: None)
    assert c["negative_control"] == "environment_not_enforced"


def test_matrix_scope_controls_cover_jobs_runs_incidents_kafka():
    ids = {c["id"] for c in MATRIX["scope_controls"]}
    assert {"SC-jobs", "SC-runs", "SC-incidents", "SC-kafka"} <= ids
    assert {f["id"] for f in MATRIX["known_findings"]} >= {"F-API-INGEST", "XT-472"}


def test_fault_with_only_rejected_baseline_is_not_determined():
    class Rejecting(Client):
        def get_api(self, path, environment=None):
            return Probe("api", path, False, "http 422", status=422, state="unavailable")

        def es_probe(self, index, tenant="acme-retail"):
            return Probe("es_query", index, True, doc_count=0)

    spec = next(f for f in MATRIX["faults"] if f["id"] == "F13")
    env = Env(compose=lambda a: "", docker=lambda a: "", es=lambda m, p, b: {})
    entry = run_fault(spec, env, Rejecting("http://x", "http://y"), MATRIX, lambda: True, 0, 0, lambda s: None)
    assert entry["classification"] == NOT_DETERMINED and entry["skipped_reason"] and entry["owner_team"] is None


def test_f07_observe_reports_elasticsearch_ground_truth():
    def es(method, path, body):
        if path == "/_cluster/health":
            return {"status": "yellow", "unassigned_shards": 2}
        if path.startswith("/_cat/shards"):
            return {"rows": [{"index": "demo-yellow-probe", "prirep": "r", "state": "UNASSIGNED"}]}
        return {"demo-orders": {"settings": {"index.blocks.read_only_allow_delete": "true"}}}

    seen = F07().observe(Env(compose=lambda a: "", docker=lambda a: "", es=es))
    assert seen["cluster_status"] == "yellow" and seen["unassigned_shards"] == 2
    assert seen["indices_with_block_settings"] == ["demo-orders"]


def test_demo_compose_enables_otel_exporter_over_grpc_and_collector_receives_it():
    compose = yaml.safe_load((ROOT / "docker-compose.demo-pipeline.yml").read_text())
    shared = compose["x-dataobs-env"]
    assert shared["OTEL_SDK_DISABLED"] == "false"
    assert (
        shared["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://otel-collector:4317"
        and shared["OTEL_EXPORTER_OTLP_PROTOCOL"] == "grpc"
    )
    assert compose["services"]["api"]["environment"]["OTEL_SERVICE_NAME"] == "dataobs-api"
    collector = yaml.safe_load((ROOT / "scripts/demo/config/otel-collector-demo.yaml").read_text())
    assert collector["receivers"]["otlp"]["protocols"]["grpc"]["endpoint"].endswith(":4317")


def test_quality_worker_gets_demo_quality_rules():
    compose = yaml.safe_load((ROOT / "docker-compose.demo-pipeline.yml").read_text())
    qw = compose["services"]["quality-worker"]
    assert qw["environment"]["DATAOBS_CONFIG"] == "/config/quality-demo.yaml"
    assert any("quality-demo.yaml" in v for v in qw["volumes"])
    rules = yaml.safe_load((ROOT / "scripts/demo/config/quality-demo.yaml").read_text())["quality_rules"]
    assert rules and all(r["dataset"] and r["checks"] for r in rules)
    from src.quality.checks import supported_check_types

    assert {c["type"] for r in rules for c in r["checks"]} <= set(supported_check_types())


def test_log_scrub_removes_generated_secrets_and_bounds_size():
    env_text = "ELASTIC_PASSWORD=abc123secret\nPG_PASSWORD=pgsecret99\nTOPIC_PARTITIONS=3\n"
    secrets = collect_logs.secret_values(env_text)
    assert secrets == ["abc123secret", "pgsecret99"] or set(secrets) == {"abc123secret", "pgsecret99"}
    clean = collect_logs.scrub("login abc123secret ok\npg pgsecret99\nTOPIC_PARTITIONS=3", secrets)
    assert "abc123secret" not in clean and "pgsecret99" not in clean and "TOPIC_PARTITIONS=3" in clean
    big = "\n".join(f"line {i}" for i in range(10000))
    bounded = collect_logs.bound(big, 2000)
    assert bounded.startswith("[truncated: kept the last 2000") and bounded.endswith("line 9999")
    assert collect_logs.bound("short", 2000) == "short"


def test_decoy_500_windows_counts_inside_and_outside_with_measured_range():
    log = (
        "\n".join(
            f"decoy-1 | 2026-12-19T10:{m:02d}:{s:02d}.000Z POST northstar-ledger-load -> HTTP 500: x"
            for m, s in ((8, 59), (10, 30), (11, 44))
        )
        + "\ndecoy-1 | 2026-12-19T10:09:00.000Z POST ok -> HTTP 200"
    )
    fault = {"id": "F07", "injected_at": "2026-12-19T10:08:36+00:00", "restored_at": "2026-12-19T10:11:37+00:00"}
    out = collect_logs.decoy_500_windows(log, [fault])
    assert out["count"] == 3 and out["last"].startswith("2026-12-19T10:11:44")
    assert out["faults"]["F07"]["inside"] == 2 and out["faults"]["F07"]["outside"] == 1
    assert datetime.fromisoformat(out["first"]).tzinfo == timezone.utc


def test_workflow_retains_full_logs_not_last_200_lines():
    text = (ROOT / ".github/workflows/demo-pipeline.yml").read_text()
    assert "scripts.demo.lib.collect_logs" in text and "--tail=200" not in text


def test_short_secret_values_are_not_scrubbed():
    from scripts.demo.lib.collect_logs import secret_values

    assert secret_values("API_KEY=true\nDB_PASSWORD=averylongsecret1\n") == ["averylongsecret1"]


def test_quality_worker_facts_separate_registration_from_errors():
    from scripts.demo.lib.collect_logs import quality_worker_facts

    log = "Registered 2 quality check job(s)\nError running check 'row_count' for dataset 'orders'\n"
    facts = quality_worker_facts(log)
    assert facts["registered_jobs"] == 2 and facts["check_errors"] == 1 and facts["check_fail_lines"] == 0
    assert quality_worker_facts("nothing")["registration_line_seen"] is False


def test_environment_leak_gates_signals():
    from scripts.demo.verify.signals import failed_controls_for

    ctl = [
        {"id": "SC-jobs", "result": "pass", "negative_control": "environment_not_enforced", "covers": ["/api/v1/jobs"]}
    ]
    assert failed_controls_for({"api_paths": ["/api/v1/jobs"]}, ctl) == ["SC-jobs"]


def test_report_flags_scope_accepted_only_surfaces():
    from scripts.demo.report import scope_section

    doc = {
        "scope_controls": [
            {
                "id": "SC-incidents",
                "path": "/x",
                "tenant": "t",
                "environment": "e",
                "result": "pass",
                "kind": "scope_accepted_only",
            }
        ]
    }
    assert "Scope accepted only" in "\n".join(scope_section(doc))
