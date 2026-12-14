"""Guards that keep evidence-source remaps honest: local-class evidence never reaches rank 3 in production."""

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from scripts.security.evaluate_security_posture import STATE_RANK, evaluate

ROOT = Path(__file__).parents[2]
SHA = "a" * 40
# Static report producers. The owner approved the hosted_static class (docs/security/evidence-classes.md); each static
# producer is local or hosted_static, never plain hosted, so a relabel needs a visible registry change.
STATIC_MEMBERS = {
    "route-security-report.json",
    "secret-handling-report.json",
    "workflow-security-report.json",
    "dependency-report.json",
    "contract-report.json",
    "artifacts-contracts.xml",
}


def _load(name):
    return yaml.safe_load((ROOT / "docs/security" / name).read_text())


def _artifact(evidence_type, env, status="valid", sha=SHA):
    item = {
        "evidence_type": evidence_type,
        "repository": "Jagadeeshck/DataObs",
        "sha": sha,
        "workflow": "ci",
        "workflow_run_id": "1",
        "attempt": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tool": "pytest/8",
        "producer": "Security Team",
        "verifier": "Independent Verifier",
        "environment_class": env,
        "status": status,
    }
    item["checksum"] = hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return item


def _sources():
    return _load("security-evidence-sources.yaml")["sources"]


def _all_types(controls):
    return {e for c in controls["controls"] for e in c["required_evidence"]}


def _hosted_ceiling(controls):
    doc = copy.deepcopy(controls)
    for c in doc["controls"]:
        if c["implementation_state"] != "not_applicable":
            c["implementation_state"] = "hosted_tested"
    return doc


def _rows(artifacts, controls=None):
    controls = controls or _load("security-controls.yaml")
    report = evaluate(_hosted_ceiling(controls), _load("security-evidence-registry.yaml"), artifacts, SHA, "production")
    return {r["control_id"]: r for r in report["controls"]}


def test_local_class_sources_never_reach_hosted_tested_even_with_raised_ceiling():
    controls, sources = _load("security-controls.yaml"), _sources()
    artifacts = [_artifact(t, sources[t]["environment_class"]) for t in _all_types(controls) if t in sources]
    rows = _rows(artifacts)
    # hosted_static artifacts built without run identity (event, head SHA) do not qualify, so they stay below rank 3 too.
    local_types = {t for t, s in sources.items() if s["environment_class"] in {"local", "hosted_static"}}
    checked = 0
    for c in controls["controls"]:
        if set(c["required_evidence"]) & local_types:
            row = rows[c["id"]]
            assert row["blocker"], c["id"]
            assert STATE_RANK[row["effective_state"]] < 3, c["id"]
            checked += 1
    # 12 before security-final-coverage Part 1. SEC-AUTHN-001, SEC-AUTHZ-002, SEC-AUDIT-002 and SEC-OPERATIONS-001 moved wholly
    # onto hosted platform phases (token-claims, iam-governance + tenant + privileged-access, audit-redaction, support-bundle),
    # so they no longer touch a local or hosted_static source: 12 - 4 = 8; SEC-AUTHZ-001 (route-authz) is the fifth: 7. Asserted exactly so a silent drop is caught.
    # SEC-AUDIT-001 (audit-coverage, remediation now exercised) is the sixth: 6. SEC-SECRETS-002 (audit-redaction +
    # support-bundle + telemetry-leak, the collector now part of the certification install) is the seventh: 5.
    assert checked == 5


def test_artifact_labelled_hosted_for_a_local_source_is_a_provenance_defect_not_a_remap():
    # The evaluator trusts the class carried by the artifact; the source registry is where the class is fixed.
    # Static producers may only be local or hosted_static, so a relabel cannot slip through to plain hosted.
    for name, spec in _sources().items():
        if spec.get("member") in STATIC_MEMBERS:
            assert spec["environment_class"] in {"local", "hosted_static"}, name


@pytest.mark.parametrize("kind", ["missing", "failed", "wrong_sha"])
def test_hosted_class_source_without_valid_current_evidence_blocks(kind):
    controls, sources = _load("security-controls.yaml"), _sources()
    hosted_types = {t for t, s in sources.items() if s["environment_class"] == "hosted"}
    artifacts = [
        _artifact(
            t, "hosted", status="failed" if kind == "failed" else "valid", sha="b" * 40 if kind == "wrong_sha" else SHA
        )
        for t in hosted_types
        if kind != "missing"
    ]
    rows = _rows(artifacts)
    checked = 0
    for c in controls["controls"]:
        if c["implementation_state"] != "not_applicable" and set(c["required_evidence"]) & hosted_types:
            assert rows[c["id"]]["blocker"], c["id"]
            checked += 1
    assert checked > 0


def test_hosted_valid_evidence_with_independent_verifier_is_the_only_path_to_rank_three():
    controls, sources = _load("security-controls.yaml"), _sources()
    target = next(
        c
        for c in controls["controls"]
        if all(sources.get(e, {}).get("environment_class") == "hosted" for e in c["required_evidence"])
    )
    row = _rows([_artifact(e, "hosted") for e in target["required_evidence"]])[target["id"]]
    assert not row["blocker"] and row["effective_state"] == "hosted_tested"
    row = _rows([_artifact(e, "local") for e in target["required_evidence"]])[target["id"]]
    assert row["blocker"] and row["effective_state"] == "local_tested"


REMAPPED_BY_FINAL_COVERAGE = {
    "SEC-AUTHN-001": {"token-claims-hosted"},
    "SEC-AUTHZ-001": {"route-authz-hosted"},
    "SEC-AUTHZ-002": {"iam-governance-hosted", "tenant-hosted", "privileged-test"},
    "SEC-AUDIT-001": {"audit-coverage-hosted"},
    "SEC-AUDIT-002": {"audit-redaction-hosted"},
    "SEC-OPERATIONS-001": {"support-bundle-hosted"},
    "SEC-SECRETS-002": {"audit-redaction-hosted", "support-bundle-hosted", "telemetry-leak-hosted"},
}
# Controls whose live coverage is incomplete stay on their previous sources (see evidence-remap table).
NOT_REMAPPED: dict[str, str] = {}
RAISED_BY_ROUTE_POLICY_COVERAGE = {"SEC-AUTHZ-001", "SEC-AUDIT-001", "SEC-SECRETS-002", "SEC-BACKUP-001"}


def test_final_coverage_remaps_point_only_at_hosted_phase_sources():
    controls, sources = {c["id"]: c for c in _load("security-controls.yaml")["controls"]}, _sources()
    for control_id, expected in REMAPPED_BY_FINAL_COVERAGE.items():
        assert set(controls[control_id]["required_evidence"]) == expected
        for name in expected:
            assert sources[name]["environment_class"] == "hosted" and sources[name]["validator"] == "phase_pass"
            assert sources[name]["workflow"] == "team-0-first-supported-platform-release-v1.yml"
    for control_id, source in NOT_REMAPPED.items():
        assert source in controls[control_id]["required_evidence"], control_id
    # Owner-approved ceilings (maxima, never independently_verified). This PR raises the three controls whose live phases
    # passed in the local platform trial, plus SEC-BACKUP-001 (separately approved). The effective state still needs valid
    # hosted evidence on the release SHA (see test_remapped_controls_block_without_valid_current_hosted_evidence).
    assert all(controls[c]["implementation_state"] == "hosted_tested" for c in RAISED_BY_ROUTE_POLICY_COVERAGE)
    # Owner-approved ceilings: remapped rows may declare hosted_tested (a maximum), never independently_verified.
    assert all(controls[c]["implementation_state"] == "hosted_tested" for c in REMAPPED_BY_FINAL_COVERAGE)
    assert not any(c["implementation_state"] == "independently_verified" for c in controls.values())
    assert not any(controls[c]["implementation_state"] == "hosted_tested" for c in NOT_REMAPPED)


@pytest.mark.parametrize("kind", ["missing", "failed", "wrong_sha", "local"])
def test_remapped_controls_block_without_valid_current_hosted_evidence(kind):
    sources = _sources()
    for control_id, needed in REMAPPED_BY_FINAL_COVERAGE.items():
        artifacts = [
            _artifact(
                name,
                "local" if kind == "local" else "hosted",
                status="failed" if kind == "failed" else "valid",
                sha="b" * 40 if kind == "wrong_sha" else SHA,
            )
            for name in needed
            if kind != "missing" and name in sources
        ]
        row = _rows(artifacts)[control_id]
        assert row["blocker"], (control_id, kind)
        assert STATE_RANK[row["effective_state"]] < 3, (control_id, kind)


def test_remapped_controls_reach_rank_three_only_with_every_hosted_item_valid():
    for control_id, needed in REMAPPED_BY_FINAL_COVERAGE.items():
        rows = _rows([_artifact(n, "hosted") for n in sorted(needed)])
        assert not rows[control_id]["blocker"] and rows[control_id]["effective_state"] == "hosted_tested", control_id
        partial = _rows([_artifact(n, "hosted") for n in sorted(needed)[1:]])
        if len(needed) > 1:
            assert partial[control_id]["blocker"], control_id
