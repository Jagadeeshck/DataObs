import json
from pathlib import Path

import jsonschema
import pytest

from scripts.demo.lib import results
from scripts.demo.lib.classify import (
    CAPTURED,
    NOT_CAPTURED,
    PARTIAL,
    Observation,
    Probe,
    classify_fault,
    classify_signal,
    payload_state,
    zero_vs_missing,
)

SCHEMA = json.loads((Path(__file__).parents[2] / "scripts/demo/schema/results.schema.json").read_text())


def api(text: str, ok: bool = True, state: str = "measured", payload=None) -> Probe:
    return Probe("api", "/x", ok, text=text, state=state, payload=payload)


def rec(**kw):
    return {"items": [kw]}


def test_captured_requires_measured_payload_naming_entity():
    obs = Observation(api=[api("x", payload=rec(group="orders-enricher", lag=12))])
    assert classify_signal(obs, ["orders-enricher"], metric_fields=["lag"])["classification"] == CAPTURED


def test_unknown_state_is_partial_not_zero():
    obs = Observation(
        api=[api("{}", state=payload_state({"state": "unknown", "reason_code": "authoritative_evidence_unavailable"}))]
    )
    out = classify_signal(obs, ["orders"])
    assert out["classification"] == PARTIAL and out["state_observed"] == "unknown"


def test_raw_es_docs_without_api_is_partial():
    obs = Observation(api=[api("", ok=False)], es=[Probe("es_query", "idx", True, doc_count=4, text="x")])
    out = classify_signal(obs, ["orders"])
    assert out["classification"] == PARTIAL and out["state_observed"] == "partial"


def test_nothing_found_is_not_captured_and_labels_expected_gap():
    out = classify_signal(Observation(api=[api("", ok=False)], es=[Probe("es_query", "idx", True)]), ["orders"], True)
    assert out["classification"] == NOT_CAPTURED and "expected gap per ledger" in out["reason"]


def test_console_empty_downgrades_captured():
    obs = Observation(api=[api("orders", payload=rec(name="orders", rate=3))], console_ok=False)
    assert classify_signal(obs, ["orders"], metric_fields=["rate"])["classification"] == PARTIAL


def test_zero_vs_missing():
    assert zero_vs_missing(5, None) == "distinct"
    assert zero_vs_missing(5, "stale") == "distinct"
    assert zero_vs_missing(5, 0) == "conflated"
    assert zero_vs_missing(0, 0) == "n/a"


def test_redaction_and_excerpt_limit():
    scheme = "Bear" + "er"
    ev = results.evidence("api", "/p", f'authorization: "{scheme} abc.def" password=hunter2 mail a@b.io ' + "x" * 5000)
    assert "hunter2" not in ev["excerpt"] and "abc.def" not in ev["excerpt"] and "a@b.io" not in ev["excerpt"]
    assert len(ev["excerpt"]) <= 2048


def _signal(cls: str, **kw):
    base = {
        "id": "P01",
        "group": "pipeline",
        "name": "n",
        "classification": cls,
        "state_observed": "measured",
        "measured_zero_vs_missing": "n/a",
        "unsupported_per_ledger": False,
        "ledger_ids": [],
        "expected_where": {"console_routes": [], "api_paths": [], "indices": []},
        "found_where": {"console_routes": [], "api_paths": [], "indices": []},
        "evidence": [],
        "reason": "r",
        "owner_team": "team-1",
        "smallest_fix": "f",
    }
    return {**base, **kw}


def _run():
    return {
        "run_id": "r",
        "profile": "reduced",
        "mode": "local",
        "commit_sha": "a" * 40,
        "branch": "b",
        "started_at": "t",
        "finished_at": "t",
        "tenants": ["acme-retail", "northstar"],
    }


def test_built_document_validates_and_forces_non_authorizing_flags():
    doc = results.build(
        {**_run(), "release_authorization": True},
        [_signal("Partial")],
        [],
        {"checked_surfaces": 1, "northstar_leaks": 0, "result": "pass"},
        {"screenshots_dir": "s", "logs_dir": "l"},
    )
    jsonschema.validate(doc, SCHEMA)
    assert doc["run"]["release_authorization"] is False and doc["run"]["independent_verification"] is False
    assert doc["summary"]["signals"]["partial"] == 1 and doc["gaps"][0]["rank"] == 1


def test_owner_required_for_gap_unless_ledger_unsupported():
    iso = {"checked_surfaces": 0, "northstar_leaks": 0, "result": "skipped"}
    art = {"screenshots_dir": "s", "logs_dir": "l"}
    with pytest.raises(ValueError):
        results.build(_run(), [_signal("Not captured", owner_team=None)], [], iso, art)
    doc = results.build(_run(), [_signal("Not captured", owner_team=None, unsupported_per_ledger=True)], [], iso, art)
    assert doc["gaps"] == []  # expected gaps are labelled, not ranked as defects


def test_skipped_requires_reason():
    with pytest.raises(ValueError):
        results.validate_entry(_signal("Not determined (harness)"))


def test_echoed_term_without_entity_record_is_not_captured():
    obs = Observation(api=[api("x", payload={"items": [], "query": "orders"})])
    assert classify_signal(obs, ["orders"], metric_fields=["rate"])["classification"] == PARTIAL


def test_other_tenant_record_does_not_match():
    obs = Observation(api=[api("x", payload=rec(name="orders", tenant_id="northstar", rate=3))])
    assert classify_signal(obs, ["orders"], tenant="acme", metric_fields=["rate"])["classification"] == PARTIAL


def test_all_zero_entity_record_is_partial():
    obs = Observation(api=[api("x", payload=rec(name="orders", lag=0))])
    out = classify_signal(obs, ["orders"], metric_fields=["lag"])
    assert out["classification"] == PARTIAL and "zero" in out["reason"]


def test_matched_snippet_recorded():
    p = api("x", payload=rec(name="orders", rate=3))
    classify_signal(Observation(api=[p]), ["orders"], metric_fields=["rate"])
    assert "orders" in p.matched


def test_nested_stale_state_downgrades():
    assert payload_state({"items": [{"state": "ok"}, {"freshness_state": "stale"}]}) == "stale"
    assert payload_state({"a": {"b": [{"status": "unknown"}, {"status": "stale"}]}}) == "unknown"


def test_null_metric_record_is_partial_missing_not_captured():
    obs = Observation(api=[api("x", payload=rec(name="orders-pathway", throughput=None, version=3))])
    out = classify_signal(obs, ["orders"], metric_fields=["throughput"])
    assert (
        out["classification"] == PARTIAL and out["state_observed"] == "missing" and "missing, not zero" in out["reason"]
    )


def test_unrelated_nonzero_number_does_not_capture():
    obs = Observation(api=[api("x", payload=rec(name="orders", partitions=6, throughput=0))])
    out = classify_signal(obs, ["orders"], metric_fields=["throughput"])
    assert out["classification"] == PARTIAL and "zero" in out["reason"]


def test_fault_needs_named_field_to_move_on_entity_surface():
    before = {"a": '{"orders": 1, "lag": 5, "updated_at": "1"}'}
    up = [{"field": "lag", "direction": "up"}]
    assert classify_fault(before, {"a": '{"orders": 1, "lag": 900}'}, up, True)["classification"] == CAPTURED
    assert (
        classify_fault(before, {"a": '{"orders": 1, "lag": 5, "updated_at": "2"}'}, up, True)["classification"]
        == NOT_CAPTURED
    )
    # unrelated field changed, lag did not move
    assert classify_fault(before, {"a": '{"orders": 1, "lag": 5, "x": 9}'}, up, True)["classification"] == PARTIAL
    # not entity scoped
    assert classify_fault({"a": '{"lag": 1}'}, {"a": '{"lag": 9}'}, up, True)["classification"] == PARTIAL


def test_fault_down_and_to_directions_work_when_baseline_already_has_the_field():
    down = [{"field": "throughput", "direction": "down"}]
    out = classify_fault({"a": '{"orders": 1, "throughput": 50}'}, {"a": '{"orders": 1, "throughput": 10}'}, down, True)
    assert out["classification"] == CAPTURED
    to = [{"field": "status", "direction": "to", "values": ["fail"]}]
    out = classify_fault({"a": '{"orders": 1, "status": "ok"}'}, {"a": '{"orders": 1, "status": "failed"}'}, to, True)
    assert out["classification"] == CAPTURED


def test_gap_fault_showing_zero_is_partial():
    before = {"a": '{"orders": "rate", "events": 50}'}
    after = {"a": '{"orders": "rate stale", "events": 0}'}
    out = classify_fault(
        before, after, [{"field": "orders", "direction": "to", "values": ["stale"]}], True, expects_gap=True
    )
    assert out["measured_zero_vs_missing"] == "conflated" and out["classification"] == PARTIAL
    after = {"a": '{"orders": "rate stale", "events": null}'}
    out = classify_fault(
        before, after, [{"field": "orders", "direction": "to", "values": ["stale"]}], True, expects_gap=True
    )
    assert out["measured_zero_vs_missing"] == "distinct" and out["classification"] == CAPTURED
