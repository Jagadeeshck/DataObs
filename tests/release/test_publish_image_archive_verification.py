"""The publish job downloads image archives with a `pattern:` (one folder per artifact); verify that layout."""

import hashlib
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/release/verify_image_archives.sh"
WORKFLOW = ROOT / ".github/workflows/beta-1-release-candidate.yml"
COMPONENTS = [
    "api",
    "console",
    "quality-worker",
    "scanner-worker",
    "monitor-runtime",
    "pathway-worker",
    "kafka-observer",
]


def _layout(root: Path, components=COMPONENTS) -> Path:
    base = root / "image-evidence"
    for c in components:
        d = base / f"team-0-image-{c}"
        d.mkdir(parents=True)
        data = f"archive-{c}".encode()
        (d / f"{c}.tar").write_bytes(data)
        # exactly as build-scan writes it: `sha256sum image-evidence/<c>.tar`
        (d / f"{c}.tar.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  image-evidence/{c}.tar\n")
        (d / "provenance.json").write_text("{}")
    return base


def _run(base: Path, components=COMPONENTS):
    return subprocess.run(
        ["bash", str(SCRIPT), str(base), *components], capture_output=True, text=True, cwd=base.parent, check=False
    )


def test_real_download_layout_passes(tmp_path):
    result = _run(_layout(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "verified 7" in result.stdout


def test_tampered_archive_fails(tmp_path):
    base = _layout(tmp_path)
    (base / "team-0-image-api" / "api.tar").write_bytes(b"tampered")
    assert _run(base).returncode != 0


@pytest.mark.parametrize(
    "mutation", ["missing_dir", "extra_dir", "missing_checksum", "extra_tar", "bad_line", "symlink"]
)
def test_set_and_shape_are_fail_closed(tmp_path, mutation):
    base = _layout(tmp_path)
    api = base / "team-0-image-api"
    if mutation == "missing_dir":
        subprocess.run(["rm", "-r", str(base / "team-0-image-console")], check=True)
    elif mutation == "extra_dir":
        (base / "team-0-image-rogue").mkdir()
    elif mutation == "missing_checksum":
        (api / "api.tar.sha256").unlink()
    elif mutation == "extra_tar":
        (api / "other.tar").write_bytes(b"x")
    elif mutation == "bad_line":
        digest = hashlib.sha256(b"archive-api").hexdigest()
        (api / "api.tar.sha256").write_text(f"{digest}  ../../etc/passwd\n")
    else:
        (api / "api.tar").unlink()
        (api / "api.tar").symlink_to(api / "provenance.json")
    assert _run(base).returncode != 0


def test_empty_root_fails(tmp_path):
    (tmp_path / "image-evidence").mkdir()
    assert _run(tmp_path / "image-evidence").returncode != 0


def test_workflow_publish_step_uses_pattern_safe_verifier_and_matches_matrix():
    wf = yaml.safe_load(WORKFLOW.read_text())
    matrix = [i["component"] for i in wf["jobs"]["build-scan"]["strategy"]["matrix"]["include"]]
    steps = wf["jobs"]["publish"]["steps"]
    run = next(s["run"] for s in steps if "Re-verify" in s.get("name", ""))
    m = re.search(r"verify_image_archives\.sh image-evidence ([\w -]+)", run)
    assert m, run
    assert sorted(m.group(1).split()) == sorted(matrix)


def test_no_workflow_checksum_loop_cds_into_pattern_folders():
    """`cd <artifact folder> && sha256sum -c` is wrong for checksums written with workspace-relative paths."""
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        text = path.read_text()
        if "pattern:" in text and "sha256sum -c" in text:
            assert 'cd "$(dirname' not in text, path


def test_release_workflow_scripts_use_python3_where_no_setup_python():
    """certification-gate and release-manifest run on the bare runner; they must not depend on a `python` alias."""
    import re as _re

    wf = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    for job in ("certification-gate", "release-manifest"):
        steps = wf["jobs"][job]["steps"]
        assert not any("setup-python" in s.get("uses", "") for s in steps)
        for s in steps:
            assert not _re.search(r"(?m)(^|[\s(])python(\s|\b['\"]?\s)(-|scripts/)", s.get("run", "") or ""), s
            assert "'python scripts" not in (s.get("run") or "")
