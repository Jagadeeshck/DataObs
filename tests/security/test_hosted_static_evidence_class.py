"""hosted_static evidence class: owner-approved policy (docs/security/evidence-classes.md), one test per rule."""

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from scripts.security.build_evidence_inventory import PRODUCER, VERIFIER, item_checksum
from scripts.security.evaluate_security_posture import (
    BEHAVIOUR_CATEGORIES,
    HOSTED_STATIC_EVIDENCE_TYPES,
    STATE_RANK,
    evaluate,
    evidence_rank,
    hosted_static_findings,
)

ROOT = Path(__file__).parents[2]
SHA = "a" * 40
STATIC_TYPES = {
    "route-security",
    "secret-scan",
    "workflow-security",
    "dependency-report",
    "configuration-review",
    "contract-test",
}
BEHAVIOUR_TYPES = {
    "oidc-hosted",
    "tenant-hosted",
    "hosted-tls",
    "backup-hosted",
    "dr-hosted",
    "privileged-test",
    "audit-coverage-hosted",
}


def _load(name):
    return yaml.safe_load((ROOT / "docs/security" / name).read_text())


def _artifact(evidence_type, env="hosted_static", **overrides):
    item = {
        "evidence_type": evidence_type,
        "repository": "Jagadeeshck/DataObs",
        "sha": SHA,
        "workflow": ".github/workflows/x.yml",
        "workflow_run_id": "1",
        "attempt": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tool": "validator:state_json",
        "producer": PRODUCER,
        "verifier": VERIFIER,
        "environment_class": env,
        "run_event": "workflow_dispatch",
        "run_head_sha": SHA,
        "status": "valid",
    }
    item.update(overrides)
    item["checksum"] = hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return item


def _controls_with(control_id, **changes):
    doc = copy.deepcopy(_load("security-controls.yaml"))
    for c in doc["controls"]:
        if c["implementation_state"] != "not_applicable":
            c["implementation_state"] = "hosted_tested"
        if c["id"] == control_id:
            c.update(changes)
    return doc


def _row(control_id, artifacts, **changes):
    report = evaluate(
        _controls_with(control_id, **changes), _load("security-evidence-registry.yaml"), artifacts, SHA, "production"
    )
    return next(r for r in report["controls"] if r["control_id"] == control_id)


def _control(control_id):
    return next(c for c in _load("security-controls.yaml")["controls"] if c["id"] == control_id)


STATIC_CONTROL = "SEC-SECRETS-001"  # category secrets, verification_method secret-scan, evidence secret-scan


def test_policy_constants_match_the_owner_decision():
    assert HOSTED_STATIC_EVIDENCE_TYPES == STATIC_TYPES
    assert {
        "authentication",
        "authorization",
        "tenancy",
        "audit",
        "privileged-access",
        "backup",
        "disaster-recovery",
    } <= (BEHAVIOUR_CATEGORIES)
    assert not (BEHAVIOUR_TYPES & HOSTED_STATIC_EVIDENCE_TYPES)


def test_qualifying_evidence_reaches_rank_three_and_no_higher():
    row = _row(STATIC_CONTROL, [_artifact("secret-scan")])
    assert row["effective_state"] == "hosted_tested" and not row["blocker"]
    assert evidence_rank([_artifact("secret-scan")]) == 3  # a distinct verifier never lifts it to 4


def test_local_class_stays_below_rank_three():
    row = _row(STATIC_CONTROL, [_artifact("secret-scan", env="local")])
    assert STATE_RANK[row["effective_state"]] < 3 and row["blocker"]


@pytest.mark.parametrize(
    "overrides,reason",
    [
        ({"run_event": "pull_request"}, "RUN_NOT_WORKFLOW_DISPATCH"),
        ({"run_event": ""}, "RUN_NOT_WORKFLOW_DISPATCH"),
        ({"run_head_sha": "b" * 40}, "RUN_SHA_NOT_RELEASE_SHA"),
        ({"run_head_sha": ""}, "RUN_SHA_NOT_RELEASE_SHA"),
        ({"verifier": ""}, "NO_VERIFIER"),
    ],
)
def test_unqualified_run_stays_below_rank_three(overrides, reason):
    row = _row(STATIC_CONTROL, [_artifact("secret-scan", **overrides)])
    assert STATE_RANK[row["effective_state"]] < 3 and row["blocker"]
    assert row["remediation_code"] == f"HOSTED_STATIC_NOT_QUALIFIED:{reason}"


def test_wrong_sha_item_is_rejected():
    row = _row(STATIC_CONTROL, [_artifact("secret-scan", sha="b" * 40)])
    assert row["blocker"] and row["evidence_state"] == "failed" and row["remediation_code"] == "WRONG_SHA"


def test_missing_run_identity_fields_do_not_qualify():
    item = _artifact("secret-scan")
    for key in ("run_event", "run_head_sha"):
        item.pop(key)
    item["checksum"] = item_checksum(item)
    row = _row(STATIC_CONTROL, [item])
    assert STATE_RANK[row["effective_state"]] < 3


@pytest.mark.parametrize(
    "control_id,evidence_type",
    [
        ("SEC-BACKUP-001", "backup-hosted"),
        ("SEC-DR-001", "dr-hosted"),
        ("SEC-TENANCY-001", "tenant-hosted"),
        ("SEC-AUTHN-002", "oidc-hosted"),
        ("SEC-CRYPTO-001", "hosted-tls"),
        ("SEC-PRIV-001", "privileged-test"),
        ("SEC-AUDIT-001", "audit-coverage-hosted"),
    ],
)
def test_behaviour_controls_can_never_use_the_class(control_id, evidence_type):
    row = _row(control_id, [_artifact(evidence_type)])
    assert row["blocker"] and row["evidence_state"] == "failed"
    assert row["remediation_code"].startswith("HOSTED_STATIC_REJECTED:")
    assert STATE_RANK[row["effective_state"]] < 3


def test_authorization_control_cannot_use_a_hosted_static_route_security_item():
    # SEC-AUTHZ-001 is evidenced by the hosted route-authz phase; a relabelled static route report is a misuse.
    rejections, _ = hosted_static_findings(_artifact("route-security"), _control("SEC-AUTHZ-001"), SHA)
    assert any("BEHAVIOUR_CONTROL" in r for r in rejections) and _control("SEC-AUTHZ-001")["required_evidence"] == [
        "route-authz-hosted"
    ]


def test_behaviour_category_alone_rejects_a_static_looking_control():
    row = _row(STATIC_CONTROL, [_artifact("secret-scan")], category="tenancy")
    assert row["blocker"] and "BEHAVIOUR_CONTROL" in row["remediation_code"]


def test_non_static_verification_method_is_rejected():
    row = _row(STATIC_CONTROL, [_artifact("secret-scan")], verification_method="hosted-tls")
    assert row["blocker"] and "VERIFICATION_METHOD_NOT_STATIC" in row["remediation_code"]


def test_non_static_evidence_type_is_rejected_even_for_a_static_control():
    rejections, _ = hosted_static_findings(_artifact("unit-test"), _control(STATIC_CONTROL), SHA)
    assert rejections == ["EVIDENCE_TYPE_NOT_STATIC"]
    for evidence_type in BEHAVIOUR_TYPES:
        assert (
            "EVIDENCE_TYPE_NOT_STATIC"
            in hosted_static_findings(_artifact(evidence_type), _control(STATIC_CONTROL), SHA)[0]
        )


def test_mixed_control_is_capped_at_the_weakest_item():
    # hosted_static plus a hosted item: rank 3, never 4 (no independence claim).
    assert evidence_rank([_artifact("secret-scan"), _artifact("security-test", env="hosted")]) == 3
    assert evidence_rank([_artifact("secret-scan"), _artifact("unit-test", env="local")]) == 2


def test_registry_assigns_the_class_only_to_static_sources_with_a_hosted_dispatch_producer():
    controls = _load("security-controls.yaml")["controls"]
    sources = _load("security-evidence-sources.yaml")["sources"]
    moved = {t for t, s in sources.items() if s["environment_class"] == "hosted_static"}
    assert moved == {"secret-scan", "workflow-security", "dependency-report", "configuration-review", "contract-test"}
    for name in moved:
        spec = sources[name]
        assert name in HOSTED_STATIC_EVIDENCE_TYPES and spec["kind"] in {"self_artifact", "workflow_artifact"}
        users = [c for c in controls if name in c["required_evidence"]]
        assert users, name
        for c in users:
            assert c["verification_method"] in HOSTED_STATIC_EVIDENCE_TYPES, c["id"]
            assert c["category"] not in BEHAVIOUR_CATEGORIES, c["id"]
    # route-security is eligible but its only consumer was an authorization control; it now has no source entry.
    assert "route-security" not in sources
    for name, spec in sources.items():
        if name in BEHAVIOUR_TYPES:
            assert spec["environment_class"] != "hosted_static", name


def test_every_moved_producer_is_a_dispatchable_workflow_on_a_hosted_runner():
    sources = _load("security-evidence-sources.yaml")["sources"]
    producers = {
        "secret-scan": "team-0-security-compliance-evidence-v1.yml",
        "workflow-security": "team-0-security-compliance-evidence-v1.yml",
        "dependency-report": "team-0-security-compliance-evidence-v1.yml",
        "configuration-review": sources["configuration-review"]["workflow"],
        "contract-test": sources["contract-test"]["workflow"],
    }
    for name, workflow in producers.items():
        doc = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())
        triggers = doc.get("on", doc.get(True))
        assert "workflow_dispatch" in triggers, name
        assert all(not str(j.get("runs-on", "")).startswith("self-hosted") for j in doc["jobs"].values()), name


def test_builder_records_run_identity_and_verifier_rechecks_it():
    from scripts.security import build_evidence_inventory as b
    from scripts.security import verify_evidence_inventory as v

    spec = {
        "validator": "state_json",
        "artifact": "a",
        "member": "m",
        "kind": "self_artifact",
        "environment_class": "hosted_static",
    }
    ctx = b.Context(sha=SHA, repository="Jagadeeshck/DataObs", run_id="7")
    run = {"id": 7, "event": "workflow_dispatch", "head_sha": SHA, "run_attempt": 1}
    item = b.make_item(
        "secret-scan",
        spec,
        ctx=ctx,
        run=run,
        artifact={"id": 1},
        archive_sha256="0" * 64,
        member_data=b"{}",
        status="valid",
        reason=None,
        hosted_runner=True,
    )
    assert (
        item["environment_class"] == "hosted_static"
        and item["run_event"] == "workflow_dispatch"
        and item["run_head_sha"] == SHA
    )
    local = b.make_item(
        "secret-scan",
        spec,
        ctx=ctx,
        run=run,
        artifact={"id": 1},
        archive_sha256="0" * 64,
        member_data=b"{}",
        status="valid",
        reason=None,
        hosted_runner=False,
    )
    assert local["environment_class"] == "local"
    # The verifier refuses a class the registry does not assign to the evidence type.
    forged = {**item, "evidence_type": "secret-scan"}
    forged["checksum"] = item_checksum(forged)
    assert v.verify_item(forged, {"secret-scan": {**spec, "environment_class": "local"}}, client=None, ctx=ctx) == (
        "ENVIRONMENT_CLASS_NOT_IN_REGISTRY"
    )
