"""Rules for migration-manifest changes in scripts/check_team_boundaries.py."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_team_boundaries", ROOT / "scripts/check_team_boundaries.py")
boundaries = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(boundaries)

MANIFEST = boundaries.MANIFEST
DOC = boundaries.OWNERSHIP_DOC
BASE_MANIFEST = (
    'A = Migration(\n    "0001_first",\n)\nB = Migration(\n    "0002_second",\n)\nPLAN = [\n    A,\n    B,\n]\n'
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _doc(*ids: str) -> str:
    return "# Migration ownership\n\n| Migration ID | Owner |\n|---|---|\n" + "".join(
        f"| `{m}` | Team 0 |\n" for m in ids
    )


def _write(repo: Path, manifest: str, doc: str) -> None:
    (repo / MANIFEST).write_text(manifest)
    (repo / DOC).write_text(doc)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / MANIFEST).parent.mkdir(parents=True)
    (tmp_path / DOC).parent.mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "test")
    _write(tmp_path, BASE_MANIFEST, _doc("0001_first", "0002_second"))
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


def _commit(repo: Path, manifest: str, doc: str) -> list[str]:
    _write(repo, manifest, doc)
    _git(repo, "commit", "-q", "-am", "change")
    return boundaries.check_migration_manifest(repo, "main", immutability_ok=True)


def _added(*names: str) -> str:
    blocks = "".join(f'{n.upper()[5:]} = Migration(\n    "{n}",\n)\n' for n in names)
    refs = "".join(f"    {n.upper()[5:]},\n" for n in names)
    return BASE_MANIFEST.replace("PLAN = [", blocks + "PLAN = [").replace("    B,\n]", "    B,\n" + refs + "]")


def test_unchanged_manifest_passes(repo: Path) -> None:
    assert boundaries.check_migration_manifest(repo, "main", immutability_ok=False) == []


def test_registered_contiguous_additive_migration_passes(repo: Path) -> None:
    assert _commit(repo, _added("0003_third"), _doc("0001_first", "0002_second", "0003_third")) == []


def test_immutability_failure_is_rejected(repo: Path) -> None:
    _write(repo, _added("0003_third"), _doc("0001_first", "0002_second", "0003_third"))
    _git(repo, "commit", "-q", "-am", "change")
    errors = boundaries.check_migration_manifest(repo, "main", immutability_ok=False)
    assert any("check_migration_immutability.py failed" in e for e in errors)


def test_modified_existing_line_is_rejected(repo: Path) -> None:
    manifest = _added("0003_third").replace('"0002_second",', '"0002_second",  # edited')
    errors = _commit(repo, manifest, _doc("0001_first", "0002_second", "0003_third"))
    assert any("removed or modified" in e for e in errors)


def test_removed_migration_is_rejected(repo: Path) -> None:
    manifest = 'A = Migration(\n    "0001_first",\n)\nPLAN = [\n    A,\n]\n'
    errors = _commit(repo, manifest, _doc("0001_first", "0002_second"))
    assert any("removed or modified" in e for e in errors)
    assert any("reordered or removed" in e for e in errors)


def test_unregistered_migration_is_rejected(repo: Path) -> None:
    errors = _commit(repo, _added("0003_third"), _doc("0001_first", "0002_second"))
    assert errors == [f"migration 0003_third: not registered to Team 0 in {DOC}"]


def test_migration_registered_to_another_team_is_rejected(repo: Path) -> None:
    doc = _doc("0001_first", "0002_second") + "| `0003_third` | Team 2 |\n"
    errors = _commit(repo, _added("0003_third"), doc)
    assert errors == [f"migration 0003_third: not registered to Team 0 in {DOC}"]


def test_gap_in_ids_is_rejected(repo: Path) -> None:
    errors = _commit(repo, _added("0004_fourth"), _doc("0001_first", "0002_second", "0004_fourth"))
    assert any("expected ID 0003" in e for e in errors)


def test_non_increasing_ids_are_rejected(repo: Path) -> None:
    doc = _doc("0001_first", "0002_second", "0003_third", "0003_again")
    errors = _commit(repo, _added("0003_third", "0003_again"), doc)
    assert any("0003_again: expected ID 0004" in e for e in errors)


def test_manifest_change_without_new_migration_is_rejected(repo: Path) -> None:
    errors = _commit(repo, BASE_MANIFEST + "# note\n", _doc("0001_first", "0002_second"))
    assert errors == ["migration manifest changed without adding a migration"]
