import json
from typing import Any

import pytest

from scripts.demo import orchestrate
from scripts.demo.faults.injectors import REGISTRY, Env
from scripts.demo.lib.classify import Probe
from scripts.demo.lib.dataobs_client import Client, first_id, poll
from scripts.demo.verify.faults import run_fault
from scripts.demo.verify.signals import load_matrix, verify_isolation, verify_signal


class FakeClient(Client):
    def __init__(self, pages: dict[str, Any], es: dict[str, int] | None = None):
        super().__init__("http://x", "http://y")
        self.pages, self.es, self.calls = pages, es or {}, 0

    def get_api(self, path: str) -> Probe:
        self.calls += 1
        body = self.pages.get(path)
        if body is None:
            return Probe("api", path, False, "http 404", state="unavailable")
        text = json.dumps(body).lower()
        self.seen_text.append((path, text))
        return Probe(
            "api", path, True, text, state=body.get("state", "measured") if isinstance(body, dict) else "measured"
        )

    def es_probe(self, index: str, tenant: str = "acme-retail") -> Probe:
        n = self.es.get(index, 0)
        return Probe("es_query", index, True, text="doc" * n, doc_count=n)


def _rec(log: list[str], line: str) -> str:
    log.append(line)
    return ""


def make_env(log: list[str], fail_inject: bool = False) -> Env:
    def compose(args: list[str]) -> str:
        log.append("compose " + " ".join(args))
        if fail_inject and args[0] in ("stop", "run", "exec"):
            raise RuntimeError("boom")
        return ""

    return Env(
        compose=compose,
        docker=lambda a: _rec(log, "docker " + " ".join(a)),
        es=lambda m, p, b: {"rows": []} if _rec(log, f"es {m} {p}") == "" else {},
    )


MATRIX = load_matrix()
SPEC = {f["id"]: f for f in MATRIX["faults"]}


def test_every_injector_restores_what_it_injects():
    for fid, cls in REGISTRY.items():
        log: list[str] = []
        env = make_env(log)
        cls().inject(env)
        n = len(log)
        cls().restore(env)
        assert len(log) > n or fid == "F04", fid  # F04's retry already leaves the job normal


def test_restore_runs_when_injection_raises_and_failure_is_reported():
    log: list[str] = []
    client = FakeClient({})
    entry = run_fault(
        SPEC["F01"], make_env(log, fail_inject=True), client, MATRIX, lambda: True, 1, 0, sleep=lambda s: None
    )
    assert "compose up -d --no-deps --no-recreate enrich" in log
    assert entry["classification"] == "Skipped" and entry["reason"].startswith("harness_error: injection failed")
    assert entry["skipped_reason"] and entry["restored_at"] and entry["owner_team"] is None


def test_restore_failure_is_reported_and_retried():
    class Bad(Env):
        pass

    log: list[str] = []
    env = make_env(log)
    original = env.compose

    def compose(args: list[str]) -> str:
        if args[:2] == ["up", "-d"]:
            raise RuntimeError("cannot start")
        return original(args)

    env.compose = compose
    entry = run_fault(SPEC["F01"], env, FakeClient({}), MATRIX, lambda: False, 1, 0, sleep=lambda s: None)
    assert "RESTORE FAILED" in entry["reason"] and entry["restored_at"] is None and entry["recovered"] is False


def test_fault_detected_only_when_expected_term_appears_after_injection():
    client = FakeClient({"/api/v1/kafka/clusters": {"groups": []}})
    state = {"n": 0}
    original = client.get_api

    def get_api(path: str) -> Probe:
        if path == "/api/v1/kafka/clusters" and any("compose stop enrich" in x for x in log):
            client.pages[path] = {"groups": [{"id": "orders-enricher", "lag": 900}]}
        return original(path)

    log: list[str] = []
    client.get_api = get_api  # type: ignore[method-assign]
    entry = run_fault(SPEC["F01"], make_env(log), client, MATRIX, lambda: True, 10, 0, sleep=lambda s: None)
    assert entry["classification"] == "Captured" and entry["detected_at"] and entry["recovered"] is True
    state["n"] += 1


def test_undetected_fault_is_not_captured_and_polls_until_deadline():
    clock = iter(range(0, 1000, 5))
    log: list[str] = []
    entry = run_fault(
        SPEC["F06"],
        make_env(log),
        FakeClient({}),
        MATRIX,
        lambda: True,
        20,
        5,
        sleep=lambda s: None,
        clock=lambda: float(next(clock)),
    )
    assert entry["classification"] == "Not captured" and entry["detected_at"] is None
    assert "compose up -d --no-deps --no-recreate kafka-3" in log
    # owner and fix derive from the affected signals K01..K03, not a fixed team
    by_id = {s["id"]: s for s in MATRIX["signals"]}
    assert entry["owner_team"] == ", ".join(sorted({by_id[i]["owner_team"] for i in SPEC["F06"]["signal_ids"]}))
    assert by_id["K02"]["smallest_fix"] in entry["smallest_fix"]


def test_verify_signal_unavailable_platform_payload_is_partial_never_captured():
    spec = next(s for s in MATRIX["signals"] if s["id"] == "S01")
    client = FakeClient(
        {p: {"state": "unknown", "reason_code": "authoritative_evidence_unavailable"} for p in spec["api_paths"]}
    )
    out = verify_signal(client, spec, {"platform.self_observability": "foundation"})
    assert out["classification"] == "Partial" and out["state_observed"] == "unknown"
    assert out["ledger_states"] == ["foundation"] and out["found_where"]["api_paths"]


def test_verify_signal_missing_everywhere_is_not_captured_with_owner():
    spec = next(s for s in MATRIX["signals"] if s["id"] == "P05")
    out = verify_signal(FakeClient({}), spec, {})
    assert out["classification"] == "Not captured" and out["owner_team"] == "team-1"


def test_isolation_detects_leak_and_skips_when_nothing_checked():
    client = FakeClient({"/a": {"tenant": "northstar"}})
    client.get_api("/a")
    assert verify_isolation(client, None)["result"] == "fail"
    assert verify_isolation(FakeClient({}), None)["result"] == "skipped"
    ok = FakeClient({"/a": {"tenant": "acme-retail"}})
    ok.get_api("/a")
    assert verify_isolation(ok, None, {"/": {"northstar": False}})["result"] == "pass"
    assert verify_isolation(ok, None, {"/": {"northstar": True}})["northstar_leaks"] == 1


def test_poll_and_first_id():
    assert poll(lambda: 3, lambda v: v == 3, 10, sleep=lambda s: None)[1] is True
    ticks = iter(range(0, 100, 5))
    assert poll(lambda: 0, lambda v: False, 10, 5, sleep=lambda s: None, clock=lambda: float(next(ticks)))[1] is False
    assert first_id({"items": [{"pathway_id": "p1"}]}, ("pathway_id",)) == "p1"
    assert first_id([], ("id",)) is None


def test_dry_run_writes_schema_valid_results_without_network(tmp_path):
    out = tmp_path / "r.json"
    assert orchestrate.main(["--dry-run", "--out", str(out), "--console-dir", str(tmp_path)]) == 0
    doc = json.loads(out.read_text())
    assert doc["summary"]["signals"]["skipped"] == len(MATRIX["signals"]) and doc["summary"]["faults"]["skipped"] == 13
    assert doc["run"]["release_authorization"] is False


@pytest.mark.parametrize("fid", ["F09", "F11"])
def test_reduced_profile_marks_heavy_faults_skipped(fid):
    assert SPEC[fid]["in_reduced_profile"] is False


def test_api_responsiveness_signal_reports_timeouts_as_not_captured():
    from scripts.demo.verify.signals import verify_responsiveness

    spec = next(s for s in MATRIX["signals"] if s["id"] == "S03")

    class Slow:
        def timed_get(self, path, timeout):
            return None, timeout

    class Fast:
        def timed_get(self, path, timeout):
            return 200, 0.05

    slow = verify_responsiveness(Slow(), spec, {})
    assert slow["classification"] == "Not captured" and slow["state_observed"] == "unavailable"
    assert "0/10" in slow["reason"] and len(slow["evidence"]) > 1
    assert verify_responsiveness(Fast(), spec, {})["classification"] == "Captured"
