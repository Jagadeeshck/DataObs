import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/team-0-privileged-access-credential-lifecycle-v1.yml"


def _tracked(path: str) -> str:
    return subprocess.run(["git", "ls-files", "--", path], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def test_artifact_directory_is_fresh_and_not_git_tracked():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    output_dir = workflow["env"]["EVIDENCE_DIR"]
    assert output_dir not in {"evidence", "evidence/"}
    assert not _tracked(output_dir)
    assert _tracked("evidence"), "fixture assumption: historical evidence/ is committed"


def test_steps_never_write_or_upload_committed_evidence_directory():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = workflow["jobs"]["static-and-unit"]["steps"]
    record = next(s for s in steps if s.get("name") == "Record truthfully pending hosted evidence")["run"]
    assert 'test ! -e "$EVIDENCE_DIR"' in record
    assert 'mkdir -p "$EVIDENCE_DIR"' in record
    assert "evidence/" not in record.replace("$EVIDENCE_DIR/", "")
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["with"]["path"] == "${{ env.EVIDENCE_DIR }}/"
