from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.release import record_upgrade_predecessor as rec
from scripts.release import validate_compatibility_policy as policy
from scripts.release.verify_upgrade_certification import sha256_file

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
RUN_ID, ATTEMPT = "4242", 1
FILES = (
    "docs/release/upgrade-policy.yaml",
    "docs/release/compatibility-matrix.yaml",
    "docs/release/supported-platform-matrix.yaml",
    "docs/release/deprecations.yaml",
    "docs/release/upgrade-sources/v1.0.0.json",
    "docs/release/upgrade-sources/v1.0.1.json",
    "docs/release/upgrade-sources/v1.0.2.json",
)


def _load(root: Path, name: str) -> Any:
    return yaml.safe_load((root / name).read_text())


def _errors(root: Path) -> list[str]:
    return policy.validate(
        _load(root, "docs/release/compatibility-matrix.yaml"),
        _load(root, "docs/release/upgrade-policy.yaml"),
        _load(root, "docs/release/deprecations.yaml"),
        root,
    )


BASELINE = Path(__file__).parent / "fixtures/upgrade_policy_baseline"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    # Recorder tests start from the pre-record state (no predecessor) so they exercise the write path; the
    # repository itself now records the certified v1.0.0 predecessor (see the test below).
    for name in ("upgrade-policy.yaml", "compatibility-matrix.yaml"):
        shutil.copyfile(BASELINE / name, tmp_path / "docs/release" / name)
    return tmp_path


def _evidence(repo: Path) -> dict[str, Any]:
    pinned = json.loads((repo / "docs/release/upgrade-sources/v1.0.0.json").read_text())
    return {
        "schema_version": "1.0",
        "kind": "upgrade-certification",
        "status": "pass",
        "evidence_class": "hosted",
        "independently_verified": True,
        "source": {
            "version": "1.0.0",
            "release_tag": "v1.0.0",
            "source_commit": pinned["source_commit"],
            "manifest_asset_sha256": pinned["release_manifest_asset_sha256"],
            "chart_digest": pinned["chart"]["digest"],
            "images": [{"component": i["component"], "digest": i["digest"]} for i in pinned["images"]],
        },
        "target": {"version": "1.0.1", "sha": SHA, "candidate_version": "1.0.1-rc.1", "platform_run_id": "111"},
        "migrations": {"unchanged": True},
        "retention": {"object_hash_equal": True, "cross_tenant_denied_before_and_after": True},
        "rollback": {"classification": "application_only_no_migration_change"},
        "workflow": {
            "name": "Team 0 upgrade certification v1",
            "file": "team-0-upgrade-certification-v1.yml",
            "run_id": RUN_ID,
            "run_attempt": str(ATTEMPT),
            "sha": SHA,
            "event": "workflow_dispatch",
        },
        "failure_reasons": [],
    }


def _write(repo: Path, evidence: dict[str, Any], **verification_overrides: Any) -> tuple[Path, Path]:
    verification = {
        "status": "pass",
        "failures": [],
        "exact_sha": SHA,
        "platform_run_id": "111",
        "workflow_run_id": RUN_ID,
        "workflow_run_attempt": str(ATTEMPT),
    }
    verification.update(verification_overrides)
    vpath = repo / "upgrade-verification.json"
    vpath.write_text(json.dumps(verification))
    evidence["verification_sha256"] = sha256_file(vpath)
    epath = repo / "upgrade-certification.json"
    epath.write_text(json.dumps(evidence))
    return epath, vpath


def _record(repo: Path, epath: Path, vpath: Path, *, write: bool = True, ancestor: bool = True):
    return rec.record(repo, epath, vpath, is_ancestor=lambda sha: ancestor, write=write)


def _snapshot(repo: Path) -> dict[str, str]:
    return {n: (repo / n).read_text() for n in FILES}


# --- today's files -------------------------------------------------------------------------------------------------
def test_repository_files_validate_and_record_exactly_the_certified_predecessors() -> None:
    """The newest predecessor is v1.0.2 (run 53200439741 on the v1.0.3 release commit, forward-only); v1.0.1 and v1.0.0
    stay as the earlier certified steps (runs 50743680735 and 50140607914). No claim without hosted evidence."""
    assert policy.main() is False
    upgrade = yaml.safe_load((ROOT / "docs/release/upgrade-policy.yaml").read_text())
    current = upgrade["current_evidence"]
    assert current["supported_predecessor"] == "1.0.2" and current["status"] == "supported_predecessor_certified"
    assert current["rollback_policy"] == "blocked_by_migration"
    assert current["evidence"]["run_id"] == "53200439741" and current["evidence"]["status"] == "pass"
    assert current["evidence"]["sha"] == "f0eb052402f716fc80ca37d3ec89460099bfa119"
    assert current["evidence"]["source_version"] == "1.0.2" and current["evidence"]["target_version"] == "1.0.3"
    supported = [(p["source"], p["target"]) for p in upgrade["paths"] if p.get("state") == "supported"]
    assert supported == [("1.0.2", "1.0.3"), ("1.0.1", "1.0.2"), ("1.0.0", "1.0.1")]
    previous = yaml.safe_load((ROOT / "docs/release/compatibility-matrix.yaml").read_text())["dimensions"]
    assert [e["version"] for e in previous["previous_dataobs"]] == ["1.0.2", "1.0.1", "1.0.0"]
    matrix = yaml.safe_load((ROOT / "docs/release/supported-platform-matrix.yaml").read_text())
    by_version = {str(p["dataobs_version"]): p for p in matrix["supported"]}
    assert by_version["1.0.3"]["upgrade_source"] == "1.0.2"
    assert by_version["1.0.3"]["rollback_policy"] == "blocked_by_migration"
    assert by_version["1.0.2"]["upgrade_source"] == "1.0.1" and by_version["1.0.1"]["upgrade_source"] == "1.0.0"
    assert by_version["1.0.2"]["rollback_policy"] == "application_only_no_migration_change"
    assert by_version["1.0.3"]["evidence_sha"] == current["evidence"]["sha"]
    assert by_version["1.0.3"]["release"]["release_workflow_run_id"] == 53310783762


def test_baseline_fixture_is_the_pre_record_state() -> None:
    upgrade = yaml.safe_load((BASELINE / "upgrade-policy.yaml").read_text())
    assert upgrade["current_evidence"]["supported_predecessor"] is None
    assert upgrade["current_evidence"]["status"] == "no_supported_predecessor"


def test_pinned_source_file_exists_for_the_future_claim() -> None:
    assert (ROOT / "docs/release/upgrade-sources/v1.0.0.json").is_file()


def test_v1_0_0_keeps_its_recorded_candidate_chart_metadata_and_final_metadata_validates() -> None:
    from scripts.release import upgrade_source

    source = upgrade_source.load(ROOT / "docs/release/upgrade-sources/v1.0.0.json")
    assert source["chart"]["package_version"] == "1.0.0-rc.1-run49811688762"
    assert source["chart"]["package_app_version"] == "1.0.0-rc.1"
    final = copy.deepcopy(source)
    final["chart"].update(package_version="1.0.0", package_app_version="1.0.0")
    assert upgrade_source.validate(final)["chart"]["package_version"] == "1.0.0"


# --- the validator rejects hand-written claims -------------------------------------------------------------------
def _claimed(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence(repo))
    _record(repo, epath, vpath)
    assert _errors(repo) == []


def _edit_policy(repo: Path, mutate) -> None:
    path = repo / "docs/release/upgrade-policy.yaml"
    doc = yaml.safe_load(path.read_text())
    mutate(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=False))


def _hand_claim(repo: Path) -> None:
    def mutate(doc: dict) -> None:
        doc["current_evidence"].update(
            supported_predecessor="1.0.0", status="supported_predecessor_certified", upgrade_source="1.0.0"
        )

    _edit_policy(repo, mutate)


def test_a_predecessor_with_no_evidence_is_rejected(repo: Path) -> None:
    _hand_claim(repo)
    assert policy.NO_EVIDENCE in _errors(repo)


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("workflow", "other.yml", policy.NO_EVIDENCE),
        ("artifact", "other-artifact", policy.NO_EVIDENCE),
        ("status", "fail", policy.NO_EVIDENCE),
        ("run_id", "abc", policy.NO_EVIDENCE),
        ("sha", "short", policy.NO_EVIDENCE),
        ("source_version", "0.9.0", policy.NOT_PINNED),
        ("source_release_manifest_sha256", "0" * 64, policy.NOT_PINNED),
    ],
)
def test_a_tampered_claim_is_rejected(repo: Path, key: str, value: str, expected: str) -> None:
    _claimed(repo)
    _edit_policy(repo, lambda d: d["current_evidence"]["evidence"].update({key: value}))
    assert expected in _errors(repo)


def test_a_claim_without_a_pinned_source_file_is_rejected(repo: Path) -> None:
    _claimed(repo)
    (repo / "docs/release/upgrade-sources/v1.0.0.json").unlink()
    assert policy.NOT_PINNED in _errors(repo)


def test_status_matrix_and_path_must_agree_with_the_claim(repo: Path) -> None:
    _claimed(repo)
    _edit_policy(repo, lambda d: d["current_evidence"].update(status="no_supported_predecessor"))
    assert any("status is not supported_predecessor_certified" in e for e in _errors(repo))
    _claimed_again = repo / "docs/release/compatibility-matrix.yaml"
    text = _claimed_again.read_text().replace(
        "state: supported, evidence: team-0-upgrade", "state: unknown, evidence: team-0-upgrade"
    )
    _claimed_again.write_text(text)
    assert any("previous_dataobs" in e for e in _errors(repo))


def test_matrix_naming_a_predecessor_without_policy_support_is_rejected(repo: Path) -> None:
    path = repo / "docs/release/compatibility-matrix.yaml"
    path.write_text(path.read_text().replace(rec.PREVIOUS_LINE, "    - {version: '1.0.0', state: supported}"))
    assert any("previous_dataobs" in e or "names a predecessor" in e for e in _errors(repo))


# --- the recorder -----------------------------------------------------------------------------------------------
def test_recorder_writes_exactly_the_expected_yaml_and_roundtrips(repo: Path) -> None:
    before = _snapshot(repo)
    epath, vpath = _write(repo, _evidence(repo))
    changes = _record(repo, epath, vpath)
    assert set(changes) == {"docs/release/upgrade-policy.yaml", "docs/release/compatibility-matrix.yaml"}
    after = _snapshot(repo)
    assert after["docs/release/supported-platform-matrix.yaml"] == before["docs/release/supported-platform-matrix.yaml"]
    assert after["docs/release/upgrade-sources/v1.0.0.json"] == before["docs/release/upgrade-sources/v1.0.0.json"]
    current = _load(repo, "docs/release/upgrade-policy.yaml")["current_evidence"]
    pinned = json.loads((repo / "docs/release/upgrade-sources/v1.0.0.json").read_text())
    assert current == {
        "supported_predecessor": "1.0.0",
        "status": "supported_predecessor_certified",
        "upgrade_source": "1.0.0",
        "rollback_policy": "application_only_no_migration_change",
        "evidence": {
            "workflow": "team-0-upgrade-certification-v1.yml",
            "artifact": "team-0-upgrade-certification-v1-evidence",
            "run_id": RUN_ID,
            "run_attempt": ATTEMPT,
            "sha": SHA,
            "source_version": "1.0.0",
            "target_version": "1.0.1",
            "source_release_manifest_sha256": pinned["release_manifest_asset_sha256"],
            "status": "pass",
        },
    }
    paths = _load(repo, "docs/release/upgrade-policy.yaml")["paths"]
    assert paths[0] == {
        "source": "1.0.0",
        "target": "1.0.1",
        "state": "supported",
        "evidence": "team-0-upgrade-certification-v1-evidence",
    }
    original_paths = yaml.safe_load((BASELINE / "upgrade-policy.yaml").read_text())["paths"]
    assert paths[1:] == original_paths  # the other rows are untouched
    assert _load(repo, "docs/release/compatibility-matrix.yaml")["dimensions"]["previous_dataobs"] == [
        {"version": "1.0.0", "state": "supported", "evidence": "team-0-upgrade-certification-v1-evidence"}
    ]
    assert _errors(repo) == []
    # idempotent
    assert _record(repo, epath, vpath) == {}


def test_dry_run_writes_nothing(repo: Path) -> None:
    before = _snapshot(repo)
    epath, vpath = _write(repo, _evidence(repo))
    changes = _record(repo, epath, vpath, write=False)
    assert changes and _snapshot(repo) == before


def test_platform_profile_updated_only_when_the_release_is_recorded(repo: Path) -> None:
    path = repo / "docs/release/supported-platform-matrix.yaml"
    text = path.read_text()
    profile = text.split("\n  - profile:")[0].split("supported:\n", 1)
    block = text[text.index("  - profile:") :]
    copy_block = block.replace('dataobs_version: "1.0.0"', 'dataobs_version: "1.0.1"')
    path.write_text(text.rstrip("\n") + "\n" + copy_block)
    assert profile
    epath, vpath = _write(repo, _evidence(repo))
    _record(repo, epath, vpath)
    profiles = {
        p["dataobs_version"]: p for p in _load(repo, "docs/release/supported-platform-matrix.yaml")["supported"]
    }
    assert profiles["1.0.1"]["upgrade_source"] == "1.0.0"
    assert profiles["1.0.1"]["rollback_policy"] == "application_only_no_migration_change"
    assert profiles["1.0.0"]["upgrade_source"] is None  # the released v1.0.0 profile is never rewritten


@pytest.mark.parametrize(
    ("mutate", "verification", "ancestor", "needle"),
    [
        (lambda e: e.update(status="fail"), {}, True, "not a passing upgrade-certification"),
        (lambda e: e.update(failure_reasons=["x"]), {}, True, "not a passing upgrade-certification"),
        (lambda e: e.update(evidence_class="local_docker"), {}, True, "not hosted"),
        (lambda e: e.update(independently_verified=False), {}, True, "not hosted and independently verified"),
        (lambda e: e["workflow"].update(file="other.yml"), {}, True, "not produced by a dispatch"),
        (lambda e: e["workflow"].update(event="pull_request"), {}, True, "not produced by a dispatch"),
        (lambda e: e["source"].update(version="0.9.0"), {}, True, "no pinned release source"),
        (lambda e: e["source"].update(manifest_asset_sha256="0" * 64), {}, True, "pinned release source"),
        (lambda e: e["source"]["images"][0].update(digest="sha256:" + "0" * 64), {}, True, "pinned release source"),
        (lambda e: e["migrations"].update(unchanged=False), {}, True, "migrations"),
        (lambda e: e["retention"].update(object_hash_equal=False), {}, True, "retention"),
        (lambda e: e["rollback"].update(classification="rollback_not_applicable_first_release"), {}, True, "rollback"),
        (lambda e: None, {"status": "fail"}, True, "verification did not pass"),
        (lambda e: None, {"failures": ["boom"]}, True, "verification did not pass"),
        (lambda e: None, {"exact_sha": "b" * 40}, True, "different sha or run"),
        (lambda e: None, {"workflow_run_id": "1"}, True, "different sha or run"),
        (lambda e: None, {}, False, "not an ancestor of HEAD"),
        (lambda e: e.update(environment_class="local_docker"), {}, True, "local evidence"),
    ],
)
def test_a_failing_or_tampered_fixture_writes_nothing(repo: Path, mutate, verification, ancestor, needle) -> None:
    evidence = _evidence(repo)
    mutate(evidence)
    before = _snapshot(repo)
    epath, vpath = _write(repo, evidence, **verification)
    with pytest.raises(rec.RecordError) as error:
        _record(repo, epath, vpath, ancestor=ancestor)
    assert needle in str(error.value)
    assert _snapshot(repo) == before
    assert _errors(repo) == []  # still the unclaimed, valid state


def test_a_verification_file_changed_after_the_evidence_was_built_is_refused(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence(repo))
    vpath.write_text(json.dumps({"status": "pass", "failures": [], "note": "edited"}))
    with pytest.raises(rec.RecordError, match="does not match the digest"):
        _record(repo, epath, vpath)


def test_a_different_recorded_predecessor_is_not_overwritten(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence(repo))
    _record(repo, epath, vpath)
    other = _evidence(repo)
    other["source"]["version"] = "0.9.9"
    shutil.copyfile(
        repo / "docs/release/upgrade-sources/v1.0.0.json", repo / "docs/release/upgrade-sources/v0.9.9.json"
    )
    text = (repo / "docs/release/upgrade-sources/v0.9.9.json").read_text()
    doc = json.loads(text)
    doc.update(version="0.9.9", release_tag="v0.9.9")
    for item in doc["images"]:
        item["tag"] = "0.9.9"
    doc["chart"].update(version="0.9.9", package_version="0.9.9-rc.1-run1", package_app_version="0.9.9-rc.1")
    (repo / "docs/release/upgrade-sources/v0.9.9.json").write_text(json.dumps(doc))
    other["source"]["manifest_asset_sha256"] = doc["release_manifest_asset_sha256"]
    e2, v2 = _write(repo, other)
    before = _snapshot(repo)
    with pytest.raises(rec.RecordError, match="already recorded"):
        _record(repo, e2, v2)
    assert _snapshot(repo) == before


def _run(**over: Any) -> dict[str, Any]:
    run = {
        "id": int(RUN_ID),
        "head_sha": SHA,
        "status": "completed",
        "event": "workflow_dispatch",
        "path": ".github/workflows/team-0-upgrade-certification-v1.yml",
        "conclusion": "success",
        "run_attempt": 1,
        "repository": {"full_name": "o/r"},
    }
    run.update(over)
    return run


def _zip(repo: Path, epath: Path, vpath: Path) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(epath, "upgrade-certification.json")
        z.write(vpath, "upgrade-verification.json")
    return buf.getvalue()


def _fetch(tmp_path: Path, repo: Path, run: dict[str, Any], *, artifacts: list | None = None):
    epath, vpath = _write(repo, _evidence(repo))
    data = _zip(repo, epath, vpath)
    arts = (
        [{"name": rec.policy.UPGRADE_ARTIFACT, "workflow_run": {"id": run["id"]}}] if artifacts is None else artifacts
    )
    dest = tmp_path / "dl"
    dest.mkdir()
    return rec.fetch_run_evidence(
        RUN_ID,
        repository="o/r",
        target_sha=SHA,
        get_run=lambda _: run,
        list_artifacts=lambda _: arts,
        fetch=lambda _: data,
        dest=dest,
    )


def test_a_qualifying_run_yields_its_artifact_files(repo: Path, tmp_path: Path) -> None:
    epath, vpath = _fetch(tmp_path, repo, _run())
    assert json.loads(epath.read_text())["workflow"]["run_id"] == RUN_ID and vpath.exists()


@pytest.mark.parametrize(
    "over,needle",
    [
        ({"path": ".github/workflows/other.yml"}, "missing_qualifying_run"),
        ({"head_sha": "b" * 40}, "missing_qualifying_run"),
        ({"event": "push"}, "missing_qualifying_run"),
        ({"repository": {"full_name": "x/y"}}, "missing_qualifying_run"),
        ({"conclusion": "failure"}, "run_conclusion_not_success"),
    ],
)
def test_a_run_that_does_not_qualify_is_rejected(repo: Path, tmp_path: Path, over: dict, needle: str) -> None:
    with pytest.raises(rec.RecordError, match=needle):
        _fetch(tmp_path, repo, _run(**over))


def test_a_run_without_the_artifact_is_rejected(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(rec.RecordError, match="artifact_missing_or_ambiguous"):
        _fetch(tmp_path, repo, _run(), artifacts=[])


def test_a_fetched_run_for_another_id_is_rejected(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(rec.RecordError, match="does not match"):
        _fetch(tmp_path, repo, _run(id=999))


def test_evidence_not_matching_the_fetched_run_is_refused(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence(repo))
    with pytest.raises(rec.RecordError, match="run id differs"):
        rec.record(repo, epath, vpath, is_ancestor=lambda s: True, run_id="1", target_sha=SHA)
    with pytest.raises(rec.RecordError, match="target sha differs"):
        rec.record(repo, epath, vpath, is_ancestor=lambda s: True, run_id=RUN_ID, target_sha="c" * 40)


def test_cli_rejects_hand_crafted_files_and_needs_a_run(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    epath, vpath = _write(repo, _evidence(repo))
    with pytest.raises(SystemExit):  # no run id: caller-supplied files are not an accepted input
        rec.main(["--evidence", str(epath), "--verification", str(vpath), "--root", str(repo)])
    monkeypatch.setenv("GH_TOKEN", "x")
    monkeypatch.setattr(rec, "_get_json", lambda *a, **k: _run(conclusion="failure"))
    before = _snapshot(repo)
    code = rec.main(["--run-id", RUN_ID, "--repository", "o/r", "--target-sha", SHA, "--root", str(repo), "--write"])
    assert code == 1 and "REFUSED" in capsys.readouterr().err
    assert _snapshot(repo) == before
    assert rec.git_ancestor("0" * 40, root=ROOT) is False
    assert copy.deepcopy(rec.PREVIOUS_LINE) in (BASELINE / "compatibility-matrix.yaml").read_text()


def test_digit_only_values_are_written_as_strings(repo: Path) -> None:
    """An all-digit SHA or a hex digest such as 1e5... must not be re-read as a number."""
    evidence = _evidence(repo)
    evidence["target"]["sha"] = "1" * 40
    evidence["workflow"]["run_id"] = "1234567890"
    epath, vpath = _write(repo, evidence, exact_sha="1" * 40, workflow_run_id="1234567890")
    _record(repo, epath, vpath)
    block = _load(repo, "docs/release/upgrade-policy.yaml")["current_evidence"]["evidence"]
    assert block["sha"] == "1" * 40 and block["run_id"] == "1234567890"
    assert _errors(repo) == []


def _evidence_pair(repo: Path, source: str, target: str) -> dict[str, Any]:
    pinned = json.loads((repo / f"docs/release/upgrade-sources/v{source}.json").read_text())
    evidence = _evidence(repo)
    evidence["source"] = {
        "version": source,
        "release_tag": f"v{source}",
        "source_commit": pinned["source_commit"],
        "manifest_asset_sha256": pinned["release_manifest_asset_sha256"],
        "chart_digest": pinned["chart"]["digest"],
        "images": [{"component": i["component"], "digest": i["digest"]} for i in pinned["images"]],
    }
    evidence["target"] = {**evidence["target"], "version": target, "candidate_version": f"{target}-rc.1"}
    return evidence


def test_a_newer_certified_upgrade_advances_the_predecessor_and_keeps_the_older_path(repo: Path) -> None:
    """Regression for the v1.0.2 verification: the recorder refused 1.0.1 -> 1.0.2 once 1.0.0 was recorded."""
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.0", "1.0.1"))
    _record(repo, epath, vpath)
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.1", "1.0.2"))
    changes = _record(repo, epath, vpath)
    assert set(changes) == {"docs/release/upgrade-policy.yaml", "docs/release/compatibility-matrix.yaml"}
    upgrade = _load(repo, "docs/release/upgrade-policy.yaml")
    current = upgrade["current_evidence"]
    assert current["supported_predecessor"] == "1.0.1" and current["upgrade_source"] == "1.0.1"
    assert current["evidence"]["source_version"] == "1.0.1" and current["evidence"]["target_version"] == "1.0.2"
    supported = [(p["source"], p["target"]) for p in upgrade["paths"] if p.get("state") == "supported"]
    assert supported == [("1.0.1", "1.0.2"), ("1.0.0", "1.0.1")]
    previous = _load(repo, "docs/release/compatibility-matrix.yaml")["dimensions"]["previous_dataobs"]
    assert [e["version"] for e in previous] == ["1.0.1", "1.0.0"]
    assert _errors(repo) == []
    assert _record(repo, epath, vpath) == {}  # idempotent


def test_advance_never_accepts_an_older_or_unrelated_upgrade(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.1", "1.0.2"))
    shutil.copyfile(
        ROOT / "docs/release/upgrade-sources/v1.0.1.json", repo / "docs/release/upgrade-sources/v1.0.1.json"
    )
    # A repo that already certified 1.0.1 -> 1.0.2 must not go back to 1.0.0 -> 1.0.1.
    _record(repo, epath, vpath)
    before = _snapshot(repo)
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.0", "1.0.1"))
    with pytest.raises(rec.RecordError, match="not a newer certified upgrade"):
        _record(repo, epath, vpath)
    assert _snapshot(repo) == before


def test_validator_rejects_an_earlier_predecessor_without_its_own_path(repo: Path) -> None:
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.0", "1.0.1"))
    _record(repo, epath, vpath)
    epath, vpath = _write(repo, _evidence_pair(repo, "1.0.1", "1.0.2"))
    _record(repo, epath, vpath)
    policy_path = repo / "docs/release/upgrade-policy.yaml"
    text = policy_path.read_text()
    policy_path.write_text(
        "\n".join(line for line in text.splitlines() if "source: 1.0.0, target: 1.0.1" not in line) + "\n"
    )
    assert any("earlier predecessor 1.0.0" in e for e in _errors(repo))


def _additive(e: dict[str, Any]) -> dict[str, Any]:
    e["migrations"] = {
        "unchanged": False,
        "additive_forward_only": True,
        "terminal_before": "0041_a",
        "terminal_at_sha": "0043_c",
    }
    e["rollback"]["classification"] = "blocked_by_migration"
    return e


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (
            lambda e: (_additive(e), e["rollback"].update(classification="application_only_no_migration_change")),
            "must be classified blocked_by_migration",
        ),
        (
            lambda e: (
                _additive(e),
                e["rollback"].update(classification="application_only_additive_migrations_retained"),
            ),
            "must be classified blocked_by_migration",
        ),
        (lambda e: (_additive(e), e["rollback"].update(classification="unvalidated")), "must be classified"),
        (
            lambda e: e["rollback"].update(classification="application_only_additive_migrations_retained"),
            "no migration ran",
        ),
        (lambda e: e["rollback"].update(classification="blocked_by_migration"), "no migration ran"),
        (
            lambda e: e["migrations"].update(unchanged=True, terminal_before="0041_a", terminal_at_sha="0043_c"),
            "terminal moved",
        ),
        (lambda e: e["migrations"].update(unchanged=False), "migrations"),
    ],
)
def test_rollback_class_must_match_whether_migrations_ran(repo: Path, mutate, needle) -> None:
    evidence = _evidence(repo)
    mutate(evidence)
    epath, vpath = _write(repo, evidence)
    with pytest.raises(rec.RecordError) as error:
        _record(repo, epath, vpath)
    assert needle in str(error.value)


def test_additive_evidence_is_accepted_and_the_class_validates(repo: Path) -> None:
    evidence = _evidence(repo)
    _additive(evidence)
    epath, vpath = _write(repo, evidence)
    _record(repo, epath, vpath)
    assert "blocked_by_migration" in policy.ROLLBACK_CLASSES
    assert "application_only_additive_migrations_retained" not in policy.ROLLBACK_CLASSES


def test_forward_only_paths_must_be_blocked_by_migration() -> None:
    declared = yaml.safe_load((ROOT / "docs/release/upgrade-policy.yaml").read_text())
    assert policy.forward_only_errors(declared) == []
    path = declared["forward_only_paths"][0]
    assert (path["source"], path["target"], path["rollback_class"]) == ("1.0.2", "1.0.3", "blocked_by_migration")
    assert path["migrations_added"] == [
        "0042_kafka_observer_lease_mapping_fields",
        "0043_lineage_impact_evaluation_mapping_fields",
    ]
    for wrong in ("application_only_no_migration_change", "application_only_additive_migrations_retained", None):
        mutated = {"forward_only_paths": [{**path, "rollback_class": wrong}]}
        assert any("must be blocked_by_migration" in e for e in policy.forward_only_errors(mutated))
    assert any(
        "manual_recovery" in e
        for e in policy.forward_only_errors({"forward_only_paths": [{**path, "manual_recovery": ""}]})
    )


def test_migration_compatibility_contract_is_forward_only_and_names_the_real_terminal() -> None:
    contract = yaml.safe_load((ROOT / "config/platform/migration-compatibility.yaml").read_text())
    assert contract["compatibility"] == "forward-only"
    assert "application-backward-compatible" not in json.dumps(contract)
    for needle in (
        "0041_privileged_access_grants",
        "0042",
        "0043",
        "unknown_orphaned_applied_ids",
        "blocked_by_migration",
    ):
        assert needle in contract["notes"], needle


@pytest.mark.parametrize("doc", ["docs/release/known-limitations.md", "docs-site/operator/known-limitations.md"])
def test_forward_only_manual_recovery_is_documented(doc: str) -> None:
    text = (ROOT / doc).read_text()
    for needle in (
        "blocked_by_migration",
        "snapshot first",
        "dataobs-system-migrations-v1",
        "0042",
        "0043_lineage_impact_evaluation_mapping_fields",
        "unknown_orphaned_applied_ids",
        "mappings and any data written to the new fields remain",
    ):
        assert needle in text, (doc, needle)
