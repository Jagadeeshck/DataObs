"""Repo scripts invoked by workflows as ``python scripts/<dir>/<name>.py`` must import from a clean cwd.

Running a file puts its own directory, not the repository root, on ``sys.path``. A script that imports a
first-party package (scripts, src, packages, services, integrations) must therefore insert the repository root
itself, or it crashes with ModuleNotFoundError on the hosted runner. This class of bug broke the verify/emit jobs
(D-25) and the release evidence selector, authorization and promotion scripts.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
INVOCATION = re.compile(r"python3?\s+(?:-[A-Za-z]+\s+)*(scripts/[A-Za-z0-9_./-]+\.py)")
FIRST_PARTY_IMPORT = re.compile(r"^\s*(?:from|import)\s+(?:scripts|src|packages|services|integrations)(?:\.|\s)", re.M)
ROOT_INSERT = re.compile(r"^\s*sys\.path\.insert\(0,", re.M)

# Release-path scripts that must also run end to end (argparse --help) from a clean cwd with no PYTHONPATH.
RELEASE_PATH_SCRIPTS = [
    "scripts/release/verify_supported_platform.py",
    "scripts/release/build_supported_platform.py",
    "scripts/release/select_producer_evidence.py",
    "scripts/release/verify_release_authorization.py",
    "scripts/release/promote_images.py",
    "scripts/release/platform_harness_evidence.py",
    "scripts/certification/assemble_data_product_evidence.py",
    "scripts/release/upgrade_source.py",
    "scripts/platform_certification/upgrade_checks.py",
]
# Shell drivers (e.g. the hosted upgrade phase) run repo scripts as files too.
SHELL_INVOCATION = re.compile(r"(scripts/[A-Za-z0-9_./-]+\.py)")


def _workflow_invoked_scripts() -> list[str]:
    found = set()
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        found.update(INVOCATION.findall(workflow.read_text()))
    for driver in sorted((ROOT / "scripts").rglob("*.sh")):
        found.update(SHELL_INVOCATION.findall(driver.read_text()))
    return sorted(path for path in found if (ROOT / path).is_file())


def test_workflow_invoked_scripts_are_discovered():
    scripts = _workflow_invoked_scripts()
    assert len(scripts) > 50
    assert "scripts/release/select_producer_evidence.py" in scripts


@pytest.mark.parametrize("script", _workflow_invoked_scripts())
def test_workflow_invoked_script_sets_repo_root_before_first_party_imports(script):
    text = (ROOT / script).read_text()
    match = FIRST_PARTY_IMPORT.search(text)
    if match is None:
        return
    found = ROOT_INSERT.search(text)
    insert = found.start() if found else -1
    assert insert != -1, f"{script} imports a first-party package but never inserts the repository root"
    assert insert < match.start(), f"{script} inserts the repository root after its first first-party import"


@pytest.mark.parametrize("script", RELEASE_PATH_SCRIPTS)
def test_release_path_script_runs_from_clean_cwd_without_pythonpath(script, tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / script), "--help"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "usage" in result.stdout.lower()


def test_release_metadata_prints_terminal_migration_from_clean_cwd(tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/release/release_metadata.py")],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert re.fullmatch(r"\d{4}_[a-z0-9_]+\n", result.stdout)
