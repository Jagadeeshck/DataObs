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


def api(text: str, ok: bool = True, state: str = "measured") -> Probe:
    return Probe("api", "/x", ok, text=text, state=state)


def test_captured_requires_measured_payload_naming_entity():
    obs = Observation(api=[api('{"group":"orders-enricher","lag":12}')])
    assert classify_signal(obs, ["orders-enricher"])["classification"] == CAPTURED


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
    obs = Observation(api=[api("orders")], console_ok=False)
    assert classify_signal(obs, ["orders"])["classification"] == PARTIAL


def test_zero_vs_missing():
    assert zero_vs_missing(5, None) == "distinct"
    assert zero_vs_missing(5, "stale") == "distinct"
    assert zero_vs_missing(5, 0) == "conflated"
    assert zero_vs_missing(0, 0) == "n/a"


def test_classify_fault_needs_new_expected_term():
    before = {"a": "lag 0"}
    assert (
        classify_fault(before, {"a": "lag 900 orders-enricher"}, ["orders-enricher"], True)["classification"]
        == CAPTURED
    )
    assert classify_fault(before, {"a": "lag 1"}, ["orders-enricher"], True)["classification"] == PARTIAL
    assert classify_fault(before, dict(before), ["orders-enricher"], True)["classification"] == NOT_CAPTURED


def test_redaction_and_excerpt_limit():
    ev = results.evidence("api", "/p", 'authorization: "Bearer abc.def" password=hunter2 mail a@b.io ' + "x" * 5000)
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
        results.validate_entry(_signal("Skipped"))
