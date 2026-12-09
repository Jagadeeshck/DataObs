"""The certify envelope derives every status from run-scoped results and is accepted by the repo validators."""
from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path

import pytest

from scripts.release import assemble_certify_envelope as asm
from scripts.release.release_metadata import terminal_migration
from scripts.release.verify_beta_candidate import read_evidence_archive, validate_evidence

SHA = "a" * 40
PASSING = '<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase name="t"/></testsuite>'
SKIPPED = '<testsuite tests="1" failures="0" errors="0" skipped="1"><testcase name="t"><skipped/></testcase></testsuite>'


def _args(directory: Path, job_status: str = "success") -> argparse.Namespace:
    return argparse.Namespace(
        evidence_dir=directory,
        repository="Jagadeeshck/DataObs",
        producer_sha=SHA,
        workflow_run_id="7",
        workflow_run_attempt="1",
        event="workflow_dispatch",
        job_status=job_status,
    )


@pytest.fixture
def recovery_ok(monkeypatch):
    monkeypatch.setattr(asm, "validate_recovery", lambda report, junit: None)


def _seed(directory: Path, junit: str = PASSING) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("security-tests.xml", "release-tests.xml", "backup-restore.xml"):
        (directory / name).write_text(junit)
    (directory / "backup-restore.json").write_text("{}")
    (directory / "deployment-smoke-report.json").write_text('{"status":"pending"}')


def test_all_evidence_passes_and_validators_accept(tmp_path, recovery_ok):
    _seed(tmp_path)
    envelope = asm.assemble(_args(tmp_path))
    assert envelope["status"] == "pass"
    by_category = {item["category"]: item["status"] for item in envelope["test_summaries"]}
    assert by_category["deployment-smoke"] == "not_run"  # pending is never reported as pass
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in tmp_path.rglob("*"):
            archive.write(path, path.relative_to(tmp_path))
    value = read_evidence_archive(buffer.getvalue(), require_inventory=True)
    entry = {
        "workflow": "beta-1-release-candidate.yml",
        "evidence_schema_version": "1.0",
        "expected_elasticsearch_version": "9.5.5",
        "required_test_categories": list(asm.REQUIRED),
    }
    run = {"id": "7", "run_attempt": "1", "event": "workflow_dispatch"}
    assert validate_evidence(entry, value, SHA, terminal_migration(), run) == []


def test_missing_recovery_evidence_is_not_pass(tmp_path, recovery_ok):
    _seed(tmp_path)
    (tmp_path / "backup-restore.xml").unlink()
    (tmp_path / "backup-restore.json").unlink()
    envelope = asm.assemble(_args(tmp_path))
    assert envelope["status"] == "fail"
    assert {i["category"]: i["status"] for i in envelope["test_summaries"]}["restore"] == "not_run"


def test_skipped_junit_fails_and_failed_job_fails(tmp_path, recovery_ok):
    _seed(tmp_path, SKIPPED)
    assert asm.assemble(_args(tmp_path))["status"] == "fail"
    _seed(tmp_path)
    assert asm.assemble(_args(tmp_path, job_status="failure"))["status"] == "fail"


def test_invalid_recovery_report_fails(tmp_path, monkeypatch):
    _seed(tmp_path)

    def boom(report, junit):
        raise ValueError("bad")

    monkeypatch.setattr(asm, "validate_recovery", boom)
    envelope = asm.assemble(_args(tmp_path))
    assert envelope["status"] == "fail"
    assert {i["category"]: i["status"] for i in envelope["test_summaries"]}["backup"] == "fail"


def test_inventory_is_run_scoped_and_relative(tmp_path, recovery_ok):
    _seed(tmp_path)
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "x.json").write_text("{}")
    paths = {i["path"] for i in asm.assemble(_args(tmp_path))["artifact_inventory"]}
    assert "nested/x.json" in paths and "evidence.json" not in paths
    assert all(not p.startswith("/") for p in paths)


def test_missing_directory_is_rejected(tmp_path):
    with pytest.raises(SystemExit):
        asm.assemble(_args(tmp_path / "absent"))


def test_workflow_never_writes_to_committed_evidence_dir():
    text = (Path(__file__).resolve().parents[2] / ".github/workflows/beta-1-release-candidate.yml").read_text()
    assert "EVIDENCE_DIR: certification-evidence" in text
    assert "'evidence/" not in text and "path: evidence\n" not in text and "_close?expand_wildcards" not in text
    assert "tenant_fixture_count" not in text
    assert "env.EVIDENCE_DIR" not in text  # artifact paths must be literal and equal EVIDENCE_DIR
    assert text.count("path: certification-evidence") == 3


def test_envelope_never_claims_certification_category(tmp_path, recovery_ok):
    _seed(tmp_path)
    (tmp_path / "certification-tests.xml").write_text(SKIPPED)  # skipped live-stack suite must not matter or be claimed
    envelope = asm.assemble(_args(tmp_path))
    assert "certification" not in {i["category"] for i in envelope["test_summaries"]}
    assert envelope["status"] == "pass"
