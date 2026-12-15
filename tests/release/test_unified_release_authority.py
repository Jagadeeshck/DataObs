from pathlib import Path

import pytest

from scripts.platform_certification.supply_chain import REQUIRED_COMPONENTS
from scripts.release.release_metadata import terminal_migration
from scripts.release.verify_release_authorization import select, validate

ROOT = Path(__file__).parents[2]
SHA = "a" * 40
STAGED = [{"component": name, "digest": "sha256:" + f"{i:064x}"} for i, name in enumerate(REQUIRED_COMPONENTS, 1)]


CHART_DIGEST = "sha256:" + "c" * 64


def authorization(**updates):
    value = {
        "repository": "Jagadeeshck/DataObs",
        "producer_sha": SHA,
        "workflow_run_id": "42",
        "terminal_migration": terminal_migration(),
        "security_gate": "PASS",
        "beta_certification": "PASS",
        "supported_platform": "kubernetes-1.34",
        "staged_images": STAGED,
        "staged_chart": {"digest": CHART_DIGEST},
        "release_authorized": True,
        "capability_gate": {"release_decision": "assemble", "target_sha": SHA, "capabilities": 18},
        "candidate_version": "0.2.0-rc.1",
        "dry_run": False,
    }
    value.update(updates)
    return value


@pytest.mark.parametrize(
    ("tag", "candidate"),
    [
        ("v0.2.0", "0.2.0-rc.1"),
        ("v0.2.0", "0.2.0-rc.7"),
        ("v0.2.0-beta.1", "0.2.0-beta.1"),
        ("v0.2.0-rc.1", "0.2.0-rc.1"),
    ],
)
def test_authorization_accepts_defined_tag_classes(tag, candidate):
    validate(
        authorization(candidate_version=candidate), repository="Jagadeeshck/DataObs", sha=SHA, tag=tag, run_id="42"
    )


@pytest.mark.parametrize(
    ("tag", "candidate"),
    [
        ("v0.2.0", "0.2.0-beta.1"),  # beta never authorizes GA
        ("v0.2.0-rc.1", "0.2.0-beta.1"),  # beta never authorizes rc
        ("v0.2.0-beta.1", "0.2.0-rc.1"),
        ("v0.2.0-rc.1", "0.2.0-rc.2"),
        ("v0.2.0-beta.1", "0.2.0-beta.2"),
        ("v1.0.0", "0.2.0-rc.1"),  # different X.Y.Z
        ("v0.2.0", "0.2.0"),
        ("v0.2.0", "0.2.0-rc.1+x"),
        ("v0.2.0", ""),
        ("v0.2.0", None),
    ],
)
def test_candidate_must_bind_to_tag(tag, candidate):
    with pytest.raises(ValueError, match="candidate_version"):
        validate(
            authorization(candidate_version=candidate), repository="Jagadeeshck/DataObs", sha=SHA, tag=tag, run_id="42"
        )


def test_missing_candidate_version_rejected():
    doc = authorization()
    del doc["candidate_version"]
    with pytest.raises(ValueError, match="candidate_version"):
        validate(doc, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


@pytest.mark.parametrize("value", [True, "false", "true", 0, None])
def test_dry_run_or_non_boolean_false_never_authorizes(value):
    with pytest.raises(ValueError, match="dry_run"):
        validate(authorization(dry_run=value), repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


def test_missing_dry_run_field_rejected():
    doc = authorization()
    del doc["dry_run"]
    with pytest.raises(ValueError, match="dry_run"):
        validate(doc, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


def _docs(**runs):
    return {rid: authorization(workflow_run_id=rid, **change) for rid, change in runs.items()}


def _select(docs, tag="v0.2.0", sha=SHA):
    return select(docs, repository="Jagadeeshck/DataObs", sha=sha, tag=tag)


def test_ga_selects_the_unique_non_dry_rc_run():
    docs = _docs(**{"1": {"dry_run": True}, "2": {}, "3": {"candidate_version": "0.2.0-beta.1"}})
    assert _select(docs) == "2"


def test_ga_with_two_rc_runs_is_ambiguous():
    docs = _docs(**{"1": {}, "2": {"candidate_version": "0.2.0-rc.2"}})
    with pytest.raises(ValueError, match="found 2"):
        _select(docs)


@pytest.mark.parametrize("tag", ["v0.2.0", "v0.2.0-rc.1"])
def test_beta_or_dry_only_runs_never_authorize(tag):
    docs = _docs(**{"1": {"candidate_version": "0.2.0-beta.1"}, "2": {"dry_run": True}})
    with pytest.raises(ValueError, match="found 0"):
        _select(docs, tag=tag)


def test_select_rejects_sha_mismatch_and_empty_and_wrong_run_id():
    with pytest.raises(ValueError, match="found 0"):
        _select(_docs(**{"1": {}}), sha="b" * 40)
    with pytest.raises(ValueError, match="found 0"):
        _select({})
    with pytest.raises(ValueError, match="found 0"):
        _select({"9": authorization(workflow_run_id="1")})


def test_select_ignores_malformed_documents():
    docs = _docs(**{"1": {}})
    docs["2"] = {"dry_run": False}
    docs["3"] = "not-a-dict"
    assert _select(docs) == "1"


@pytest.mark.parametrize(
    "change",
    [
        {"producer_sha": "b" * 40},
        {"security_gate": "INCOMPLETE"},
        {"security_gate": "UNVALIDATED"},
        {"security_gate": "FAIL"},
        {"beta_certification": "FAIL"},
        {"supported_platform": ""},
        {"release_authorized": False},
    ],
)
def test_authorization_fails_closed(change):
    with pytest.raises(ValueError):
        validate(authorization(**change), repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


def test_release_workflow_has_one_authority_and_safe_order():
    release = (ROOT / ".github/workflows/release.yml").read_text()
    candidate = (ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text()
    assert "verify_certification.py" not in release
    assert "dataobs-release-authorization" in release and "verify_release_authorization.py" in release
    assert release.index("Validate immutable authorization") < release.index("docker/login-action")
    assert "build-push-action" not in release and "docker build" not in release
    assert "current_terminal_migration.py --json" in release
    assert "name: dataobs-release-authorization" in candidate
    assert candidate.index("--enforce") < candidate.index("release_authorized':True")
    assert (
        "Independent evidence verification" not in (ROOT / ".github/workflows/beta-security-hardening.yml").read_text()
    )


def test_invalid_and_ambiguous_authority_are_rejected_by_contract():
    with pytest.raises(ValueError):
        validate(authorization(), repository="Jagadeeshck/DataObs", sha=SHA, tag="latest", run_id="42")
    release = (ROOT / ".github/workflows/release.yml").read_text()
    assert "verify_release_authorization.py select" in release and "runs.length" not in release


def test_beta_candidate_installs_pnpm_before_node_cache_and_matches_package_manager():
    import json

    text = (ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text()
    pm = json.loads((ROOT / "ui/dataobs-console/package.json").read_text())["packageManager"]
    assert pm.startswith("pnpm@")
    assert f"version: {pm.removeprefix('pnpm@')}" in text
    assert text.index("pnpm/action-setup") < text.index("actions/setup-node")


def test_candidate_workflow_accepts_rc_and_records_dry_run_and_version():
    candidate = (ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text()
    assert "-(beta|rc)\\.[0-9]+$" in candidate
    assert "'dry_run':os.environ['DRY_RUN']=='true'" in candidate
    assert "'candidate_version':os.environ['CANDIDATE_VERSION']" in candidate


def _report(**updates):
    value = {
        "target_sha": SHA,
        "release_decision": "assemble",
        "status": "pass",
        "results": [{"capability_id": "x", "mandatory": True, "status": "pass"}],
    }
    value.update(updates)
    return value


@pytest.mark.parametrize(
    "change",
    [
        {"capability_gate": None},
        {"capability_gate": {"release_decision": "block", "target_sha": SHA, "capabilities": 18}},
        {"capability_gate": {"release_decision": "assemble", "target_sha": "b" * 40, "capabilities": 18}},
        {"capability_gate": {"release_decision": "assemble", "target_sha": SHA, "capabilities": 0}},
    ],
)
def test_authorization_rejects_missing_failed_or_foreign_capability_gate(change):
    with pytest.raises(ValueError, match="capability evidence gate"):
        validate(authorization(**change), repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


def test_authorization_without_capability_gate_key_is_rejected():
    document = authorization()
    del document["capability_gate"]
    with pytest.raises(ValueError, match="capability evidence gate"):
        validate(document, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


@pytest.mark.parametrize(
    "report",
    [
        None,
        _report(target_sha="b" * 40),
        _report(release_decision="block"),
        _report(status="fail"),
        _report(results=[]),
        _report(results=[{"mandatory": True, "status": "fail"}]),
    ],
)
def test_capability_gate_binding_rejects_bad_reports(report):
    from scripts.release.verify_release_authorization import capability_gate_binding

    with pytest.raises(ValueError):
        capability_gate_binding(report, SHA)


def test_capability_gate_binding_accepts_passing_report_and_workflow_uses_it():
    from scripts.release.verify_release_authorization import capability_gate_binding

    binding = capability_gate_binding(_report(), SHA)
    validate(
        authorization(capability_gate=binding), repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42"
    )
    text = (ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text()
    assert "capability_gate_binding" in text and "'capability_gate':capability" in text
    assert text.index("capability_gate_binding") < text.index("release_authorized':True")


def _assemble_job():
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text())
    return workflow["jobs"]["assemble-candidate"]


def test_assemble_candidate_selects_producer_evidence_before_authorization():
    job = _assemble_job()
    names = [step.get("name", "") for step in job["steps"]]
    select = names.index("Select exact-SHA security and supported-platform producer evidence")
    assert select < names.index("Create fail-closed exact-SHA release authorization")
    step = job["steps"][select]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert "select_producer_evidence.py" in step["run"] and "--target-sha" in step["run"]
    assert job["permissions"].get("actions") == "read"  # needed to list runs and download artifacts


def test_assemble_candidate_never_reads_committed_evidence_tree():
    import re

    text = "\n".join(str(step.get("run", "")) for step in _assemble_job()["steps"])
    assert not re.search(
        r"(?<![\w-])evidence/(?!\*)", text.replace("certification-evidence/", "").replace("image-evidence/", "")
    )
    selector = (ROOT / "scripts/release/select_producer_evidence.py").read_text()
    assert '"evidence/' not in selector and "'evidence/" not in selector


def test_authorization_step_keeps_enforcement_unweakened():
    run = "\n".join(str(s.get("run", "")) for s in _assemble_job()["steps"])
    for required in (
        "test -f certification-evidence/security-release-gate.json",
        "--enforce",
        "gate['state']=='PASS'",
        "platform.get('status')=='pass' and platform.get('platform')",
        "capability_gate_binding",
    ):
        assert required in run
