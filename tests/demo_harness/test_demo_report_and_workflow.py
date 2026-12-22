import json
import re
from pathlib import Path

import jsonschema
import yaml

from scripts.demo import report
from scripts.demo.lib import results

ROOT = Path(__file__).parents[2]
SCHEMA = json.loads((ROOT / "scripts/demo/schema/results.schema.json").read_text())
WORKFLOW = ROOT / ".github/workflows/demo-pipeline.yml"
WHERE = {"console_routes": ["/pathways"], "api_paths": ["/api/v1/pathways"], "indices": ["dataobs-pathway-nodes-v1"]}
NOWHERE = {"console_routes": [], "api_paths": [], "indices": []}


def signal(sid, cls, group="pipeline", state="measured", unsupported=False, found=WHERE, **kw):
    entry = {
        "id": sid,
        "group": group,
        "name": f"name {sid}",
        "classification": cls,
        "state_observed": state,
        "measured_zero_vs_missing": "n/a",
        "unsupported_per_ledger": unsupported,
        "ledger_ids": ["data.pathways"],
        "expected_where": WHERE,
        "found_where": found,
        "evidence": [results.evidence("api", "/api/v1/pathways", '{"items": []} password=hunter2')],
        "reason": f"reason {sid}",
        "owner_team": "Team 1",
        "smallest_fix": f"fix {sid}",
    }
    entry.update(kw)
    return entry


def fault(fid, cls, **kw):
    entry = {
        "id": fid,
        "name": f"fault {fid}",
        "classification": cls,
        "signal_ids": ["P01"],
        "evidence": [],
        "reason": f"reason {fid}",
        "recovered": True,
        "detection_latency_s": 12.5,
        "owner_team": None,
        "smallest_fix": None,
    }
    entry.update(kw)
    return entry


def doc():
    signals = [
        signal("P01", "Captured"),
        signal("P02", "Partial", state="stale"),
        signal("P03", "Not captured", state="missing", found=NOWHERE, measured_zero_vs_missing="conflated"),
        signal("B01", "Not captured", group="platform", state="unknown", unsupported=True, found=NOWHERE),
        signal("P04", "Captured", state="measured_zero"),
        signal("P05", "Not determined (harness)", state="unavailable", found=NOWHERE, skipped_reason="dry_run"),
    ]
    faults = [
        fault("F01", "Captured"),
        fault("F02", "Not captured", detection_latency_s=None, owner_team="Team 2", smallest_fix="emit event"),
        fault(
            "F09",
            "Not determined (harness)",
            recovered=False,
            skipped_reason="reduced_profile",
            detection_latency_s=None,
        ),
    ]
    run = {
        "run_id": "r1",
        "profile": "reduced",
        "mode": "local",
        "commit_sha": "a" * 40,
        "branch": "b",
        "started_at": "t0",
        "finished_at": "t1",
        "tenants": ["acme-retail"],
    }
    isolation = {"checked_surfaces": 3, "northstar_leaks": 0, "result": "pass"}
    return results.build(run, signals, faults, isolation, {"screenshots_dir": "s", "logs_dir": "l"})


def test_fixture_matches_schema():
    jsonschema.validate(doc(), SCHEMA)


def test_report_lists_every_id_and_class():
    d = doc()
    text = report.build_report(d)
    for e in d["signals"] + d["faults"]:
        assert e["id"] in text
    for cls in ("Captured", "Partial", "Not captured", "Not determined (harness)"):
        assert cls in text
    assert "Not captured (expected, per ledger)" in text
    assert "Expected gaps per ledger" in text
    assert "Ranked gap list" in text


def test_report_separates_missing_stale_from_zero():
    text = report.build_report(doc())
    assert "MISSING (no data; not zero)" in text
    assert "STALE (old data; not zero)" in text
    assert "measured zero (a real 0)" in text
    assert "Conflated zero and missing by the product: P03" in text
    assert "Measured zero (real 0): P04" in text


def test_ranked_gaps_exclude_expected_gaps_and_have_owner_and_fix():
    text = report.build_report(doc())
    table = text.split("## Ranked gap list")[1].split("## Detail")[0]
    assert "P02" in table and "P03" in table and "B01" not in table
    assert "Team 1" in table and "fix P03" in table


def test_report_never_prints_secret_patterns():
    text = report.build_report(doc())
    assert "hunter2" not in text
    assert not re.search(r"(?i)password\s*[:=]\s*(?!\[REDACTED\])\S", text)


def test_report_states_non_authorization():
    text = report.build_report(doc())
    assert "release_authorization `false`" in text and "independent_verification `false`" in text


def test_cli_writes_file(tmp_path):
    src = tmp_path / "results.json"
    src.write_text(json.dumps(doc()))
    out = tmp_path / "r" / "report.md"
    assert report.main(["--results", str(src), "--out", str(out)]) == 0
    assert out.read_text().startswith("# DataObs end-to-end demo report")


def test_workflow_policy():
    raw = WORKFLOW.read_text()
    wf = yaml.safe_load(raw)
    assert list(wf[True]) == ["workflow_dispatch"]  # YAML parses `on` as True
    assert wf["permissions"] == {"contents": "read"}
    for job in wf["jobs"].values():
        assert "permissions" not in job
        assert "pull_request_target" not in raw
    assert "actions/cache" not in raw
    assert not re.search(r"^\s*cache:", raw, re.M)
    assert "secrets." not in raw
    assert "persist-credentials: false" in raw
    steps = wf["jobs"]["demo"]["steps"]
    down = [s for s in steps if "down" in s.get("run", "") and s.get("if") == "always()"]
    assert down
    uploads = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    assert uploads and uploads[0]["if"] == "always()"
    assert "demo.env" not in uploads[0]["with"]["path"]


def test_normal_ingest_profile_is_default_and_has_no_banner():
    d = doc()
    assert d["run"]["ingest_profile"] == "normal" and "known_findings" not in d["run"]
    text = report.build_report(d)
    assert "ingest profile `normal`" in text and "REDUCED INGEST PROFILE" not in text


def test_reduced_ingest_profile_records_and_flags_f_api_ingest():
    base = doc()
    run = {
        k: v
        for k, v in base["run"].items()
        if k not in ("auth_mode", "release_authorization", "independent_verification")
    }
    run["ingest_profile"] = "reduced"
    d = results.build(run, base["signals"], base["faults"], base["isolation"], base["artifacts"])
    jsonschema.validate(d, SCHEMA)
    assert d["run"]["known_findings"][0]["id"] == "F-API-INGEST"
    text = report.build_report(d)
    head = text[: text.index("## Run")]
    assert "REDUCED INGEST PROFILE" in head and "F-API-INGEST" in head and "suspected" in head and "v1.0.2" in head


def test_workflow_ingest_profile_input_defaults_to_normal():
    wf = yaml.safe_load(WORKFLOW.read_text())
    spec = wf[True]["workflow_dispatch"]["inputs"]["ingest_profile"]
    assert spec["default"] == "normal" and spec["options"] == ["normal", "reduced"]
    assert "DEMO_INGEST_PROFILE" in wf["jobs"]["demo"]["env"]
