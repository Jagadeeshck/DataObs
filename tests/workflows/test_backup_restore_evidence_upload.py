"""The backup-restore evidence artifact must contain only files this run generates, with unique member names."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/beta-backup-restore.yml"


def _upload_paths() -> list[str]:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["certify"]["steps"]
    uploads = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    assert len(uploads) == 1
    assert uploads[0]["with"]["name"] == "team-0-backup-restore-v1-evidence"
    return [line.strip() for line in str(uploads[0]["with"]["path"]).splitlines() if line.strip()]


def test_upload_lists_generated_files_not_the_whole_evidence_directory():
    paths = _upload_paths()
    assert "evidence" not in paths and "evidence/" not in paths
    assert set(paths) == {"evidence/evidence.json", "evidence/results"}


def test_upload_paths_contain_no_git_tracked_files():
    # evidence/ holds tracked historical snapshots with repeated base names (README.md, audit.md, evidence-index.json);
    # uploading them produced duplicate_archive_member in the selector.
    tracked = subprocess.run(["git", "ls-files", "--", *_upload_paths()], cwd=ROOT, text=True, capture_output=True)
    assert tracked.returncode == 0
    assert tracked.stdout.strip() == ""


def test_tracked_evidence_directory_really_has_duplicate_base_names():
    # Documents why a whole-directory upload is unsafe; fails if the premise of the fix disappears.
    names = [
        Path(p).name for p in subprocess.check_output(["git", "ls-files", "evidence"], cwd=ROOT, text=True).split()
    ]
    assert len(names) != len(set(names))


def test_artifact_still_publishes_envelope_and_all_supporting_files():
    text = WORKFLOW.read_text()
    for needed in (
        "--output evidence/evidence.json",
        "evidence/results/backup-restore.xml",
        "evidence/results/backup-restore.json",
    ):
        assert needed in text
    assert "if-no-files-found: error" in text


def test_ci_security_junit_includes_real_audit_tests_for_the_audit_test_source():
    steps = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["certification-security"]["steps"]
    commands = [str(s.get("run", "")) for s in steps if "results.xml" in str(s.get("run", ""))]
    assert len(commands) == 1
    assert "tests/security/test_audit_persistence.py" in commands[0]
    assert "tests/certification/test_security.py" in commands[0]
    sources = yaml.safe_load((ROOT / "docs/security/security-evidence-sources.yaml").read_text())["sources"]
    # SEC-AUDIT-001 is evidenced by the hosted audit-coverage phase; the CI audit unit tests remain as unit coverage.
    assert "audit-test" not in sources
    assert sources["audit-coverage-hosted"]["environment_class"] == "hosted"
