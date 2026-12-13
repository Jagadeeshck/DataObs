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


def _record_script() -> str:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = workflow["jobs"]["static-and-unit"]["steps"]
    return next(s for s in steps if s.get("name") == "Record truthfully pending hosted evidence")["run"]


def _run_step(cwd: Path):
    env = {
        "PATH": __import__("os").environ["PATH"],
        "EVIDENCE_DIR": "privileged-access-evidence-output",
        "GITHUB_SHA": "a" * 40,
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    return subprocess.run(["bash", "-e", "-c", _record_script()], cwd=cwd, env=env, capture_output=True, text=True)


def test_step_executes_in_repo_like_dir_with_committed_evidence_subdirs(tmp_path):
    committed = tmp_path / "evidence" / "nested"
    committed.mkdir(parents=True)
    (committed / "historical.json").write_text("{}")
    (tmp_path / "evidence" / "old.json").write_text("{}")
    result = _run_step(tmp_path)
    assert result.returncode == 0, result.stderr
    out = tmp_path / "privileged-access-evidence-output"
    names = {p.name for p in out.iterdir()}
    assert "evidence.json" in names and "artifact-checksums.sha256" in names
    assert "nested" not in names and "old.json" not in names and "historical.json" not in names
    assert all(p.is_file() for p in out.iterdir())
    assert "historical" not in (out / "artifact-checksums.sha256").read_text()
    assert all('"status":"pending"' in p.read_text() for p in out.glob("*-report.json"))


def test_step_refuses_preexisting_evidence_dir(tmp_path):
    (tmp_path / "privileged-access-evidence-output").mkdir()
    result = _run_step(tmp_path)
    assert result.returncode != 0
