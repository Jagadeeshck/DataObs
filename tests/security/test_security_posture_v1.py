import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from scripts.release.release_decision import decide
from scripts.security.evaluate_security_posture import evaluate, validate_controls, verify_artifact
from scripts.security.validate_security_exceptions import validate as validate_exceptions
from scripts.security.validate_sensitive_outputs import inspect as inspect_sensitive
from scripts.security.validate_threat_models import validate as validate_threat_models

ROOT = Path(__file__).parents[2]


def controls():
    return yaml.safe_load((ROOT / "docs/security/security-controls.yaml").read_text())


def registry():
    return yaml.safe_load((ROOT / "docs/security/security-evidence-registry.yaml").read_text())


def artifact(
    sha="a" * 40, status="valid", created=None, evidence_type="unit-test", env="local", verifier="Security Team"
):
    x = {
        "evidence_type": evidence_type,
        "repository": "Jagadeeshck/DataObs",
        "sha": sha,
        "workflow": "ci",
        "workflow_run_id": "1",
        "attempt": 1,
        "created_at": created or datetime.now(timezone.utc).isoformat(),
        "tool": "pytest/8",
        "producer": "Security Team",
        "verifier": verifier,
        "environment_class": env,
        "status": status,
    }
    x["checksum"] = hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return x


def test_control_validation_rejects_duplicate_unknown_owner_missing_evidence_and_state():
    d = controls()
    d["controls"].append(copy.deepcopy(d["controls"][0]))
    d["controls"][0]["owner_team"] = "nobody"
    d["controls"][0]["required_evidence"] = []
    d["controls"][0]["implementation_state"] = "verified-ish"
    e = validate_controls(d)
    assert any("duplicate_control" in x for x in e)
    assert any("unknown_owner" in x for x in e)
    assert any("missing_required_evidence" in x for x in e)
    assert any("invalid_state" in x for x in e)


def test_evidence_accepts_valid_and_rejects_wrong_sha_missing_checksum_failed():
    now = datetime.now(timezone.utc)
    a = artifact()
    assert verify_artifact(a, "a" * 40, now)[0] == "valid"
    assert verify_artifact(a, "b" * 40, now)[1] == "WRONG_SHA"
    b = dict(a)
    b.pop("checksum")
    assert verify_artifact(b, "a" * 40, now)[0] == "unvalidated"
    c = artifact(status="failed")
    assert verify_artifact(c, "a" * 40, now)[1] == "EVIDENCE_FAILED"


def test_stale_registry_evidence_is_not_pass():
    d = registry()
    d["evidence"][0]["status"] = "stale"
    r = evaluate(controls(), d, [], "a" * 40, "production")
    assert r["overall_state"] != "PASS"
    assert any(x["evidence_state"] == "stale" for x in r["controls"])


def test_threat_model_missing_document_stale_review_unknown_control():
    d = {
        "review_maximum_age_days": 1,
        "threat_models": [
            {
                "threat_model_id": "x",
                "document": "missing",
                "status": "current",
                "last_reviewed": "2020-01-01",
                "relevant_controls": ["SEC-NOPE"],
            }
        ],
    }
    e = validate_threat_models(d, controls(), ROOT)
    assert {"x:missing_document", "x:stale_review", "x:unknown_control:SEC-NOPE"} <= set(e)


def test_exception_fail_closed_cases():
    base = {
        "exception_id": "x",
        "control_id": "SEC-AUTHN-001",
        "scope": "production:tenant-a",
        "owner": "Security Team",
        "approval_reference": "SEC-1",
        "compensating_controls": ["monitor"],
        "expiry": "2020-01-01T00:00:00Z",
    }
    e = validate_exceptions(controls(), {"exceptions": [base]})
    assert "x:expired" in e
    for field, value, code in [
        ("control_id", "NOPE", "unknown_control"),
        ("scope", "production:*", "wildcard_production_scope"),
        ("approval_reference", "", "missing_approval_reference"),
    ]:
        x = dict(base)
        x["expiry"] = "2099-01-01T00:00:00Z"
        x[field] = value
        assert any(code in y for y in validate_exceptions(controls(), {"exceptions": [x]}))


def test_secret_detection_never_returns_secret(tmp_path):
    secret = "Bearer abcdefghijklmnopqrstuvwxyz"
    p = tmp_path / "x"
    p.write_text("Authorization: " + secret)
    f = inspect_sensitive([p])
    assert f and secret not in json.dumps(f)
    q = tmp_path / "safe"
    q.write_text("token_reference: secret/dataobs")
    assert inspect_sensitive([q]) == []


def test_implemented_without_evidence_and_local_are_not_hosted():
    r = evaluate(controls(), registry(), [], "a" * 40, "production")
    assert r["overall_state"] in {"INCOMPLETE", "UNVALIDATED"}
    declared_hosted = [x for x in r["controls"] if x["state"] == "hosted_tested"]
    assert declared_hosted and all(x["evidence_state"] != "valid" and x["blocker"] for x in declared_hosted)
    # A local_tested declaration without evidence blocks. Synthetic row: once the owner-approved ceilings land, the real
    # document may declare no local_tested control, and the rule must still be proven.
    doc = controls()
    target = next(c for c in doc["controls"] if "production" in c["applicability"])
    target["implementation_state"] = "local_tested"
    rows = {x["control_id"]: x for x in evaluate(doc, registry(), [], "a" * 40, "production")["controls"]}
    assert rows[target["id"]]["state"] == "local_tested" and rows[target["id"]]["blocker"]


def test_critical_failed_control_fails():
    d = controls()
    d["controls"][0]["implementation_state"] = "blocked"
    reg = registry()
    reg["evidence"][0]["status"] = "failed"
    r = evaluate(d, reg, [], "a" * 40, "production")
    assert r["overall_state"] == "FAIL"


def test_release_authority_consumes_security_gate():
    m = {
        k: "pass"
        for k in (
            "deployment_certification_result",
            "security_certification_result",
            "tenant_isolation_result",
            "recovery_result",
            "upgrade_rollback_result",
            "independent_verification_result",
            "redaction_status",
            "vulnerability_policy_result",
        )
    }
    m["capability_artifact_inventory"] = []
    assert decide(m, dry_run=False, security_gate={"state": "FAIL"})["state"] == "NO_GO"
    assert decide(m, dry_run=False, security_gate={"state": "INCOMPLETE"})["state"] == "NO_GO"
    assert decide(m, dry_run=False, security_gate={"state": "PASS"})["state"] == "APPROVED_FOR_PUBLICATION"


def test_vulnerability_blocking_and_waiver_expiry_semantics():
    policy = yaml.safe_load((ROOT / "docs/security/vulnerability-policy.yaml").read_text())
    assert policy["severities"]["critical"]["state"] == "blocking"
    assert policy["severities"]["critical"]["waiver_required"]
    schema = json.loads((ROOT / "docs/security/vulnerability-exceptions.schema.json").read_text())
    assert "expires_at" in schema["items"]["required"]


def _hosted_control(state="hosted_tested"):
    ctrl = controls()
    c = ctrl["controls"][0]
    c.update(implementation_state=state, applicability=["production"], release_gate=True)
    ctrl["controls"] = [c]
    reg = {
        "evidence": [{"control_id": c["id"], "evidence_type": et, "status": "valid"} for et in c["required_evidence"]]
    }
    return ctrl, reg, c


def _items(c, **kw):
    return [artifact(evidence_type=et, **kw) for et in c["required_evidence"]]


def _row(ctrl, reg, items, sha="a" * 40):
    return evaluate(ctrl, reg, items, sha, "production")["controls"][0]


def test_declared_hosted_tested_without_evidence_blocks():
    ctrl, reg, _ = _hosted_control()
    row = _row(ctrl, reg, [])
    assert row["state"] == "hosted_tested" and row["effective_state"] == "unknown" and row["blocker"]


def test_declared_hosted_tested_with_local_evidence_blocks_and_reports_effective_state():
    ctrl, reg, c = _hosted_control()
    row = _row(ctrl, reg, _items(c, env="local"))
    assert row["evidence_state"] == "valid" and row["blocker"]
    assert (row["state"], row["effective_state"]) == ("hosted_tested", "local_tested")


@pytest.mark.parametrize("kind", ["wrong_sha", "bad_checksum", "failed"])
def test_declared_hosted_tested_with_invalid_hosted_evidence_blocks(kind):
    ctrl, reg, c = _hosted_control()
    items = _items(c, env="hosted", sha="b" * 40 if kind == "wrong_sha" else "a" * 40)
    if kind == "bad_checksum":
        items[0]["checksum"] = "0" * 64
    if kind == "failed":
        items = _items(c, env="hosted", status="failed")
    assert _row(ctrl, reg, items)["blocker"]


def test_hosted_valid_evidence_unblocks_hosted_tested_but_not_verified_claim():
    ctrl, reg, c = _hosted_control()
    row = _row(ctrl, reg, _items(c, env="hosted", verifier="Independent Verifier"))
    assert not row["blocker"] and row["effective_state"] == "hosted_tested"
    ctrl, reg, c = _hosted_control("independently_verified")
    row = _row(ctrl, reg, _items(c, env="hosted", verifier="Security Team"))
    assert row["effective_state"] == "hosted_tested"


def test_empty_inventory_remains_incomplete():
    assert evaluate(controls(), registry(), [], "a" * 40, "production")["overall_state"] == "INCOMPLETE"


# Held in #435; remapped to hosted phases and raised (hosted_tested maximum) by route-policy-coverage (#436).
RAISED_AFTER_HOLD = {"SEC-AUTHZ-001", "SEC-AUDIT-001", "SEC-SECRETS-002", "SEC-BACKUP-001"}


def test_declared_ceilings_are_maxima_never_verified_and_every_row_is_hosted_at_most():
    doc = controls()
    states = {c["id"]: c["implementation_state"] for c in doc["controls"]}
    assert "independently_verified" not in states.values()
    assert all(states[i] == "hosted_tested" for i in RAISED_AFTER_HOLD)
    assert states["SEC-RELEASE-001"] == "hosted_tested"


@pytest.mark.parametrize("kind", ["missing", "failed", "local"])
def test_raised_ceilings_block_unless_evidence_is_valid_and_hosted(kind):
    # Ceilings are maxima: missing or failed evidence blocks, and local evidence never reaches rank 3.
    doc, reg = controls(), registry()
    raised = [c for c in doc["controls"] if c["implementation_state"] == "hosted_tested"]
    assert raised
    types = {t for c in raised for t in c["required_evidence"]}
    items = (
        []
        if kind == "missing"
        else [
            artifact(
                evidence_type=t,
                env="local" if kind == "local" else "hosted",
                status="failed" if kind == "failed" else "valid",
            )
            for t in types
        ]
    )
    rows = {r["control_id"]: r for r in evaluate(doc, reg, items, "a" * 40, "production")["controls"]}
    for c in raised:
        row = rows[c["id"]]
        assert row["effective_state"] != "hosted_tested", c["id"]
        if "production" in c["applicability"]:
            assert row["blocker"], c["id"]
