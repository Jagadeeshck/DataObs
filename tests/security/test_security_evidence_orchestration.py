import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.security.build_security_evidence import REQUIRED_REPORTS, build
from scripts.security.create_security_release_gate import create
from scripts.security.verify_security_evidence import verify

SHA_A = "a" * 40
SHA_B = "b" * 40


def runtime_reports(path: Path, sha: str = SHA_A) -> None:
    path.mkdir()
    for name in REQUIRED_REPORTS:
        body = {"repository": "Jagadeeshck/DataObs", "sha": sha, "status": "pass"}
        if name == "evidence-inventory.json":
            body["evidence"] = []
        if name == "security-posture-report.json":
            body["overall_state"] = "INCOMPLETE"
        if name == "security-release-gate.json":
            body["state"] = "INCOMPLETE"
            body["release_authorized"] = False
            body["workflow_run_id"] = "1"
        (path / name).write_text(json.dumps(body))


def provenance() -> dict[str, str]:
    return {"workflow": "test.yml", "workflow_run_id": "1", "run_attempt": "1", "event": "test"}


def test_builder_requires_explicit_current_run_reports(tmp_path, monkeypatch):
    source = tmp_path / "runtime"
    runtime_reports(source)
    (source / REQUIRED_REPORTS[0]).unlink()
    # A root-style historical copy must never be considered.
    (tmp_path / REQUIRED_REPORTS[0]).write_text(json.dumps({"sha": SHA_A}))
    monkeypatch.chdir(Path(__file__).parents[2])
    with pytest.raises(FileNotFoundError, match=REQUIRED_REPORTS[0]):
        build(source, tmp_path / "bundle", SHA_A, provenance())


def test_verifier_rejects_mixed_sha_and_checksum_tampering(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    source = tmp_path / "runtime"
    runtime_reports(source)
    bundle = tmp_path / "bundle"
    build(source, bundle, SHA_A, provenance())
    verify(bundle, SHA_A, "Jagadeeshck/DataObs")

    report = bundle / "route-security-report.json"
    report.write_text(json.dumps({"sha": SHA_B}))
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs")

    manifest = json.loads((bundle / "manifest.json").read_text())
    for item in manifest["files"]:
        if item["path"] == report.name:
            item["sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="mixed producer SHA"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs")


@pytest.mark.parametrize(
    "state,allowed", [("PASS", True), ("INCOMPLETE", False), ("UNVALIDATED", False), ("FAIL", False)]
)
def test_release_gate_is_fail_closed_but_reporting_can_complete(tmp_path, state, allowed):
    posture = tmp_path / "posture.json"
    posture.write_text(json.dumps({"repository": "Jagadeeshck/DataObs", "sha": SHA_A, "overall_state": state}))
    gate = create(posture, tmp_path / "gate.json", "local")
    assert gate["release_authorized"] is allowed
    command = [
        sys.executable,
        "scripts/security/create_security_release_gate.py",
        "--posture",
        str(posture),
        "--output",
        str(tmp_path / "enforced.json"),
        "--enforce",
    ]
    result = subprocess.run(command, cwd=Path(__file__).parents[2], check=False)
    assert (result.returncode == 0) is allowed


def _bundle(tmp_path):
    source = tmp_path / "runtime"
    runtime_reports(source)
    bundle = tmp_path / "bundle"
    build(source, bundle, SHA_A, provenance())
    return bundle


def _rewrite(bundle, name, **changes):
    path = bundle / name
    body = json.loads(path.read_text())
    body.update(changes)
    path.write_text(json.dumps(body))
    manifest = json.loads((bundle / "manifest.json").read_text())
    for item in manifest["files"]:
        if item["path"] == name:
            item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (bundle / "manifest.json").write_text(json.dumps(manifest))


def test_builder_refuses_existing_destination_with_clear_error(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    source = tmp_path / "runtime"
    runtime_reports(source)
    existing = tmp_path / "bundle"
    existing.mkdir()
    with pytest.raises(FileExistsError, match="fresh run-scoped directory"):
        build(source, existing, SHA_A, provenance())


def test_builder_refuses_git_tracked_destination_name():
    # The committed historical directory that caused the hosted FileExistsError.
    tracked = Path("team-0-security-compliance-evidence-v1-evidence")
    root = Path(__file__).parents[2]
    listed = subprocess.run(["git", "ls-files", "--", str(tracked)], cwd=root, capture_output=True, text=True)
    assert listed.stdout.strip(), "fixture assumption: historical directory is committed"
    workflow = yaml.safe_load((root / ".github/workflows/team-0-security-compliance-evidence-v1.yml").read_text())
    output_dir = workflow["env"]["EVIDENCE_DIR"]
    assert output_dir != workflow["env"]["EVIDENCE_ARTIFACT"]
    assert not subprocess.run(
        ["git", "ls-files", "--", output_dir], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    steps = "\n".join(str(s.get("run", "")) for s in workflow["jobs"]["evidence"]["steps"])
    assert '--directory "$EVIDENCE_DIR"' in steps


def test_verifier_rejects_gate_posture_inconsistency(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    bundle = _bundle(tmp_path)
    _rewrite(bundle, "security-release-gate.json", state="PASS", release_authorized=True)
    with pytest.raises(ValueError, match="does not match posture"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs")


def test_verifier_rejects_authorized_gate_without_pass(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    bundle = _bundle(tmp_path)
    _rewrite(bundle, "security-release-gate.json", release_authorized=True)
    with pytest.raises(ValueError, match="release_authorized is inconsistent"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs")


def test_verifier_rejects_wrong_run_id_and_event(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    bundle = _bundle(tmp_path)
    verify(bundle, SHA_A, "Jagadeeshck/DataObs", workflow_run_id="1", event="test")
    with pytest.raises(ValueError, match="run id mismatch"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs", workflow_run_id="2")
    with pytest.raises(ValueError, match="event mismatch"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs", event="pull_request")


def test_workflow_uses_downloaded_artifacts_for_each_boundary():
    workflow = yaml.safe_load(
        (Path(__file__).parents[2] / ".github/workflows/team-0-security-compliance-evidence-v1.yml").read_text()
    )
    jobs = workflow["jobs"]
    assert any(step.get("uses") == "actions/upload-artifact@v4" for step in jobs["validation"]["steps"])
    assert any(step.get("uses") == "actions/download-artifact@v4" for step in jobs["posture"]["steps"])
    assert any(step.get("uses") == "actions/download-artifact@v4" for step in jobs["evidence"]["steps"])
    assert any(step.get("uses") == "actions/download-artifact@v4" for step in jobs["verify"]["steps"])
    verify_run = "\n".join(str(step.get("run", "")) for step in jobs["verify"]["steps"])
    assert "downloaded-evidence" in verify_run


def test_beta_tenant_isolation_attestation_has_an_executed_adversarial_suite():
    root = Path(__file__).parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/beta-security-hardening.yml").read_text())
    commands = "\n".join(str(step.get("run", "")) for step in workflow["jobs"]["security"]["steps"])
    assert "--test-category tenant-isolation" in commands
    assert "pytest tests/security tests/certification" in commands
    suite = (root / "tests/security/test_oidc_rbac_tenant.py").read_text()
    assert "tenant-b" in suite and "fails_closed" in suite


def test_bundle_has_seven_members_including_inventory(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    assert len(REQUIRED_REPORTS) == 7 and "evidence-inventory.json" in REQUIRED_REPORTS
    bundle = _bundle(tmp_path)
    assert (bundle / "evidence-inventory.json").is_file()


def test_verifier_rejects_legacy_six_member_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[2])
    bundle = _bundle(tmp_path)
    manifest = json.loads((bundle / "manifest.json").read_text())
    manifest["files"] = [f for f in manifest["files"] if f["path"] != "evidence-inventory.json"]
    (bundle / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="exactly the required reports"):
        verify(bundle, SHA_A, "Jagadeeshck/DataObs")


def test_workflow_writes_sha_bound_inventory_into_bundle():
    root = Path(__file__).parents[2]
    text = (root / ".github/workflows/team-0-security-compliance-evidence-v1.yml").read_text()
    assert "evidence-inventory.json" in text and "GITHUB_SHA" in text
