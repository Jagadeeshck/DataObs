from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from scripts.release import select_producer_evidence as sel
from scripts.release.select_producer_evidence import (
    PLATFORM_ARTIFACT,
    PLATFORM_FILE,
    PLATFORM_WORKFLOW,
    SECURITY_ARTIFACT,
    SECURITY_WORKFLOW,
    SelectionError,
    load_platform,
    load_security,
    select,
    select_artifact,
    select_run,
)
from scripts.security.build_security_evidence import REQUIRED_REPORTS
from scripts.security.evaluate_security_posture import evaluate as evaluate_posture
from scripts.security.evaluate_security_posture import load as load_yaml

SHA = "a" * 40
OTHER = "b" * 40
REPO = "owner/repo"
ROOT = Path(__file__).parents[2]


def run(workflow=SECURITY_WORKFLOW, **changes):
    value = {
        "id": 7,
        "head_sha": SHA,
        "status": "completed",
        "conclusion": "success",
        "event": "workflow_dispatch",
        "run_attempt": 1,
        "path": f".github/workflows/{workflow}",
        "repository": {"full_name": REPO},
    }
    value.update(changes)
    return value


def artifact(name=SECURITY_ARTIFACT, **changes):
    value = {"id": 1, "name": name, "expired": False, "workflow_run": {"id": 7}, "archive_download_url": "u"}
    value.update(changes)
    return value


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def real_posture(sha=SHA, evidence=()):
    return evaluate_posture(
        load_yaml(ROOT / "docs/security/security-controls.yaml"),
        load_yaml(ROOT / "docs/security/security-evidence-registry.yaml"),
        list(evidence),
        sha,
        "production",
    )


def security_files(state="INCOMPLETE", sha=SHA, run_id="7", event="workflow_dispatch", posture=None, **gate_changes):
    files = {}
    for name in REQUIRED_REPORTS:
        body = {"repository": REPO, "sha": sha, "status": "pass"}
        if name == "evidence-inventory.json":
            body["evidence"] = []
        if name == "security-posture-report.json":
            body = posture or real_posture(sha)
            body["repository"] = REPO
            state = body["overall_state"]
        if name == "security-release-gate.json":
            body.update(state=state, release_authorized=state == "PASS", workflow_run_id=run_id)
            body.update(gate_changes)
        files[name] = json.dumps(body).encode()
    manifest = {
        "exact_sha": sha,
        "repository": REPO,
        "workflow": "w",
        "workflow_run_id": run_id,
        "run_attempt": "1",
        "event": event,
        "generated_at": "t",
        "independently_verified": False,
        "files": [{"path": n, "sha256": hashlib.sha256(d).hexdigest()} for n, d in files.items()],
    }
    files["manifest.json"] = json.dumps(manifest).encode()
    return files


def platform_doc(**changes):
    support = b"log"
    doc = {
        "schema_version": "1.0",
        "exact_sha": SHA,
        "workflow_run_id": "7",
        "status": "pass",
        "evidence_class": "hosted",
        "platform": "kubernetes-1.30",
        "kubernetes_version": "1.30.4",
        "independently_verified": True,
        "checksums": {"install.log": hashlib.sha256(support).hexdigest()},
    }
    doc.update(changes)
    return {PLATFORM_FILE: json.dumps(doc).encode(), "install.log": support}


def do_select(which, runs, arts, payload):
    def runs_for(workflow, name):
        return runs, arts

    return select(which, repository=REPO, target_sha=SHA, runs_for=runs_for, fetch=lambda _a: payload)


# ---- run selection (both producers) ----
@pytest.mark.parametrize("workflow", [SECURITY_WORKFLOW, PLATFORM_WORKFLOW])
@pytest.mark.parametrize(
    "runs,code",
    [
        ([], "missing_qualifying_run"),
        ([run(conclusion="failure")], "run_conclusion_not_success"),
        ([run(head_sha=OTHER)], "missing_qualifying_run"),
        ([run(event="pull_request")], "missing_qualifying_run"),
        ([run(status="in_progress", conclusion=None)], "missing_qualifying_run"),
        ([run(repository={"full_name": "x/y"})], "missing_qualifying_run"),
        ([run(id=1), run(id=2)], "ambiguous_successful_runs"),
        ([run(path=".github/workflows/other.yml")], "missing_qualifying_run"),
    ],
)
def test_run_selection_fails_closed(workflow, runs, code):
    for item in runs:
        if item["path"].endswith(SECURITY_WORKFLOW):
            item["path"] = f".github/workflows/{workflow}"
    with pytest.raises(SelectionError, match=code):
        select_run(runs, repository=REPO, workflow_file=workflow, target_sha=SHA)


def test_rerun_supersedes_earlier_failed_attempt():
    runs = [run(run_attempt=1, conclusion="failure"), run(run_attempt=2)]
    assert select_run(runs, repository=REPO, workflow_file=SECURITY_WORKFLOW, target_sha=SHA)["run_attempt"] == 2


def test_rerun_failure_supersedes_earlier_success():
    runs = [run(run_attempt=1), run(run_attempt=2, conclusion="failure")]
    with pytest.raises(SelectionError, match="run_conclusion_not_success"):
        select_run(runs, repository=REPO, workflow_file=SECURITY_WORKFLOW, target_sha=SHA)


@pytest.mark.parametrize(
    "arts",
    [
        [],
        [artifact(expired=True)],
        [artifact(), artifact(id=2)],
        [artifact(name="other")],
        [artifact(workflow_run={"id": 9})],
    ],
)
def test_artifact_selection_fails_closed(arts):
    with pytest.raises(SelectionError, match="artifact_missing_or_ambiguous"):
        select_artifact(arts, 7, SECURITY_ARTIFACT)


# ---- security archive ----
def test_incomplete_gate_is_returned_verbatim_not_upgraded():
    loaded = load_security(zipped(security_files("INCOMPLETE")), target_sha=SHA, repository=REPO, run=run())
    assert loaded["gate"]["state"] == "INCOMPLETE" and loaded["gate"]["release_authorized"] is False
    assert loaded["posture"]["overall_state"] == "INCOMPLETE"


def test_pass_gate_flows_through_only_when_produced(monkeypatch):
    monkeypatch.setattr(sel, "_reevaluate", lambda inventory, posture: {"overall_state": "PASS", "controls": []})
    files = security_files("PASS")
    posture = json.loads(files["security-posture-report.json"])
    posture.update(overall_state="PASS", controls=[])
    files = security_files("PASS", posture=posture)
    loaded = load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())
    assert loaded["gate"]["state"] == "PASS"


@pytest.mark.parametrize(
    "files,code",
    [
        (security_files(sha=OTHER), "security_bundle_invalid"),
        (security_files(run_id="8"), "security_bundle_invalid"),
        (security_files(event="pull_request"), "security_bundle_invalid"),
        (security_files(state="INCOMPLETE", release_authorized=True), "security_bundle_invalid"),
    ],
)
def test_security_archive_rejections(files, code):
    with pytest.raises(SelectionError, match=code):
        load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())


def test_security_checksum_tamper_rejected():
    files = security_files()
    files["route-security-report.json"] = json.dumps({"repository": REPO, "sha": SHA, "x": 1}).encode()
    with pytest.raises(SelectionError, match="checksum mismatch"):
        load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())


def test_security_missing_member_and_traversal_rejected():
    files = security_files()
    del files["route-security-report.json"]
    with pytest.raises(SelectionError, match="security_bundle_inventory_mismatch"):
        load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())
    files = security_files()
    files["../escape.json"] = b"{}"
    with pytest.raises(SelectionError, match="unsafe_archive_member"):
        load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())


def _tampered(mutate):
    files = security_files()
    posture = json.loads(files["security-posture-report.json"])
    mutate(posture)
    return security_files(posture=posture)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(overall_state="PASS"),
        lambda p: p["controls"][0].update(state="independently_verified"),
        lambda p: p["controls"][0].update(effective_state="independently_verified"),
        lambda p: p["controls"][0].update(blocker=False),
        lambda p: p["controls"].pop(),
    ],
)
def test_posture_differing_from_reevaluated_inventory_rejected(mutate):
    with pytest.raises(SelectionError, match="security_posture_inventory_mismatch"):
        load_security(zipped(_tampered(mutate)), target_sha=SHA, repository=REPO, run=run())


def test_posture_claiming_evidence_not_in_inventory_rejected():
    # Inventory is empty, so a posture computed from a valid hosted artifact cannot be reproduced.
    c = load_yaml(ROOT / "docs/security/security-controls.yaml")["controls"][0]
    posture = real_posture()
    for row in posture["controls"]:
        row.update(evidence_state="valid", blocker=False)
    posture["overall_state"] = "PASS"
    assert c
    with pytest.raises(SelectionError, match="security_posture_inventory_mismatch"):
        load_security(zipped(security_files(posture=posture)), target_sha=SHA, repository=REPO, run=run())


def test_six_member_legacy_bundle_rejected():
    files = security_files()
    manifest = json.loads(files["manifest.json"])
    del files["evidence-inventory.json"]
    manifest["files"] = [f for f in manifest["files"] if f["path"] != "evidence-inventory.json"]
    files["manifest.json"] = json.dumps(manifest).encode()
    with pytest.raises(SelectionError, match="security_bundle_inventory_mismatch"):
        load_security(zipped(files), target_sha=SHA, repository=REPO, run=run())


def test_security_non_zip_rejected():
    with pytest.raises(SelectionError, match="invalid_archive"):
        load_security(b"nope", target_sha=SHA, repository=REPO, run=run())


# ---- platform archive ----
def test_platform_valid_contract():
    doc = load_platform(zipped(platform_doc()), target_sha=SHA, run=run(PLATFORM_WORKFLOW))
    assert doc["platform"] == "kubernetes-1.30"


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"status": "fail"}, "platform_status_not_pass"),
        ({"status": "simulated"}, "platform_status_not_pass"),
        ({"evidence_class": "simulation"}, "platform_not_hosted_evidence"),
        ({"platform": " "}, "platform_name_empty"),
        ({"platform": None}, "platform_name_empty"),
        ({"kubernetes_version": ""}, "platform_kubernetes_version_empty"),
        ({"exact_sha": OTHER}, "platform_sha_mismatch"),
        ({"workflow_run_id": "8"}, "platform_run_id_mismatch"),
        ({"independently_verified": False}, "platform_not_independently_verified"),
        ({"schema_version": "9"}, "platform_schema"),
        ({"checksums": {}}, "platform_checksums_missing"),
        ({"checksums": {"install.log": "0" * 64}}, "platform_checksum_mismatch"),
        ({"checksums": {"missing.log": "0" * 64}}, "platform_checksum_mismatch"),
        ({"checksums": {PLATFORM_FILE: "0" * 64}}, "platform_checksum_mismatch"),
    ],
)
def test_platform_rejections(changes, code):
    with pytest.raises(SelectionError, match=code):
        load_platform(zipped(platform_doc(**changes)), target_sha=SHA, run=run(PLATFORM_WORKFLOW))


def test_platform_missing_file_traversal_and_duplicates():
    with pytest.raises(SelectionError, match="platform_file_missing"):
        load_platform(zipped({"other.json": b"{}"}), target_sha=SHA, run=run(PLATFORM_WORKFLOW))
    with pytest.raises(SelectionError, match="unsafe_archive_member"):
        load_platform(zipped({"../supported-platform.json": b"{}"}), target_sha=SHA, run=run(PLATFORM_WORKFLOW))
    files = platform_doc()
    files["a/" + PLATFORM_FILE] = files[PLATFORM_FILE]
    with pytest.raises(SelectionError, match="duplicate_archive_member"):
        load_platform(zipped(files), target_sha=SHA, run=run(PLATFORM_WORKFLOW))


# ---- end to end through select() ----
def test_select_security_end_to_end():
    out = do_select("security", [run()], [artifact()], zipped(security_files()))
    assert set(out) == {"security-posture-report.json", "security-release-gate.json"}


def test_select_platform_end_to_end_and_missing_run():
    out = do_select("platform", [run(PLATFORM_WORKFLOW)], [artifact(PLATFORM_ARTIFACT)], zipped(platform_doc()))
    assert out[PLATFORM_FILE]["status"] == "pass"
    with pytest.raises(SelectionError, match="missing_qualifying_run"):
        do_select("platform", [], [], b"")


def test_historical_committed_evidence_is_never_read(tmp_path, monkeypatch):
    decoy = tmp_path / "evidence"
    decoy.mkdir()
    (decoy / "supported-platform.json").write_text(json.dumps({"status": "pass", "platform": "decoy"}))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SelectionError, match="missing_qualifying_run"):
        do_select("platform", [], [], b"")
    original = Path.read_text

    def guard(self, *a, **k):
        assert "evidence" not in self.parts or "tmp" in str(self), f"read {self}"
        return original(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", guard)
    out = do_select("security", [run()], [artifact()], zipped(security_files()))
    assert out["security-release-gate.json"]["sha"] == SHA


def test_cli_refuses_existing_output_and_missing_token(tmp_path, monkeypatch):
    target = tmp_path / "security-release-gate.json"
    target.write_text("{}")
    with pytest.raises(FileExistsError):
        sel._write_new(target, {})
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["x", "--repository", REPO, "--target-sha", SHA, "--output-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        sel.main()


def test_cli_writes_nothing_for_failed_item_and_fails_on_stale_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setattr(sel, "_list", lambda *a: ([], []))
    monkeypatch.setattr("sys.argv", ["x", "--repository", REPO, "--target-sha", SHA, "--output-dir", str(tmp_path)])
    assert sel.main() == 1
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(sel, "_list", lambda *a: ([run()], [artifact()]))
    monkeypatch.setattr(sel, "_download", lambda *a: zipped(security_files()))
    (tmp_path / "security-release-gate.json").write_text("stale")
    monkeypatch.setattr(
        "sys.argv",
        ["x", "--only", "security", "--repository", REPO, "--target-sha", SHA, "--output-dir", str(tmp_path)],
    )
    assert sel.main() == 1
    assert (tmp_path / "security-release-gate.json").read_text() == "stale"
