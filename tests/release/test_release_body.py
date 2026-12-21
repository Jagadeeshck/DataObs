"""O2: GA tags create a non-prerelease with the final notes as body; rc/beta tags stay prereleases."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.release.release_body import GENERIC_PRERELEASE_BODY, ReleaseBodyError, release_body

ROOT = Path(__file__).parents[2]


def notes(tmp_path: Path, tag: str, text: str) -> None:
    (tmp_path / "docs/release").mkdir(parents=True, exist_ok=True)
    (tmp_path / f"docs/release/{tag}-release-notes.md").write_text(text)


def test_ga_tag_is_not_a_prerelease_and_uses_the_notes_without_the_separate_section(tmp_path: Path) -> None:
    notes(tmp_path, "v1.2.3", "# Notes\nbody\n## For the v0.1.0 GitHub release body (applied by the owner)\nwarning\n")
    prerelease, body = release_body("v1.2.3", tmp_path)
    assert prerelease is False and body == "# Notes\nbody\n" and "warning" not in body


@pytest.mark.parametrize("tag", ["v1.2.3-rc.1", "v1.2.3-beta.2"])
def test_rc_and_beta_tags_stay_prerelease_with_generic_body_when_no_notes(tmp_path: Path, tag: str) -> None:
    assert release_body(tag, tmp_path) == (True, GENERIC_PRERELEASE_BODY)
    notes(tmp_path, tag, "# RC notes\n")
    assert release_body(tag, tmp_path) == (True, "# RC notes\n")


def test_ga_tag_without_notes_fails(tmp_path: Path) -> None:
    with pytest.raises(ReleaseBodyError, match="requires"):
        release_body("v1.2.3", tmp_path)


@pytest.mark.parametrize("tag", ["v1.2.3", "v1.2.3-rc.1"])
def test_notes_that_still_say_draft_fail(tmp_path: Path, tag: str) -> None:
    notes(tmp_path, tag, "# Notes (DRAFT)\n")
    with pytest.raises(ReleaseBodyError, match="DRAFT"):
        release_body(tag, tmp_path)


@pytest.mark.parametrize("tag", ["latest", "1.2.3", "v1.2", "v01.2.3"])
def test_non_semver_tag_fails(tmp_path: Path, tag: str) -> None:
    with pytest.raises(ReleaseBodyError):
        release_body(tag, tmp_path)


def test_v1_0_0_notes_are_final_and_ga_ready() -> None:
    prerelease, body = release_body("v1.0.0")
    text = (ROOT / "docs/release/v1.0.0-release-notes.md").read_text()
    assert prerelease is False and "DRAFT" not in text
    assert (
        "v0.1.0 PoC pre-release" in body and "anonymous `platform_admin`" in body
    )  # security notice stays in the body
    assert "For the v0.1.0 GitHub release body" in text and "For the v0.1.0 GitHub release body" not in body
    assert "Do not deploy v0.1.0" in body
    import re

    assert not re.search(r"\b[0-9a-f]{40}\b|actions/runs/\d+|run[ _-]?id\s*[:=]?\s*\d{6,}", text)


def test_release_workflow_uses_the_script_for_kind_and_body() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["release-manifest"]["steps"]
    names = [s.get("name") for s in steps]
    assert names.index("Decide release kind and body from the tag") < names.index("Create GitHub release")
    create = next(s for s in steps if s.get("name") == "Create GitHub release")
    assert create["with"]["prerelease"] == "${{ steps.kind.outputs.prerelease == 'true' }}"
    assert create["with"]["body_path"] == "release-body.md" and "body" not in create["with"]


def test_cli_writes_body_and_reports_kind(tmp_path: Path) -> None:
    target = tmp_path / "body.md"
    done = subprocess.run(
        [sys.executable, "scripts/release/release_body.py", "--tag", "v1.0.0", "--body-file", str(target)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )  # noqa: S603
    assert (
        done.returncode == 0
        and done.stdout.strip() == "prerelease=false"
        and target.read_text().startswith("# DataObs v1.0.0")
    )
    done = subprocess.run(
        [sys.executable, "scripts/release/release_body.py", "--tag", "v9.9.9", "--body-file", str(target)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )  # noqa: S603
    assert done.returncode == 1 and "requires" in done.stderr


def test_v101_release_notes_are_final_and_cite_fixed_cves(tmp_path: Path) -> None:
    prerelease, body = release_body("v1.0.1", ROOT)
    assert prerelease is False
    assert body.startswith("# DataObs v1.0.1")
    assert "CVE-2026-107494" in body and "CVE-2026-124709" in body
    assert "DRAFT" not in body.upper()


def test_v101_cli_writes_body_file(tmp_path: Path) -> None:
    out = tmp_path / "body.md"
    subprocess.run(
        [sys.executable, "scripts/release/release_body.py", "--tag", "v1.0.1", "--body-file", str(out)],
        cwd=ROOT,
        check=True,
    )
    assert out.read_text().startswith("# DataObs v1.0.1")


@pytest.mark.parametrize(
    "text",
    [
        "# Notes\nSecurity advisory: [ADVISORY LINK: the owner inserts the advisory URL here]\n",
        "# Notes\nsee [LINK: fill in]\n",
        "# Notes\nTODO write this\n",
        "# Notes\nTBD\n",
    ],
)
def test_notes_with_an_unfilled_placeholder_fail(tmp_path: Path, text: str) -> None:
    """Regression for v1.0.2 verification: an '[ADVISORY LINK: ...]' slot would have been published as is."""
    notes(tmp_path, "v1.2.3", text)
    with pytest.raises(ReleaseBodyError, match="placeholder"):
        release_body("v1.2.3", tmp_path)


def test_ordinary_brackets_and_words_are_not_placeholders(tmp_path: Path) -> None:
    notes(tmp_path, "v1.2.3", "# Notes\n[link text](https://example.com) and a [x] checklist; CVE-2026-1 (sqlite)\n")
    assert release_body("v1.2.3", tmp_path)[1].startswith("# Notes")


@pytest.mark.parametrize("path", sorted((ROOT / "docs/release").glob("v*-release-notes.md")), ids=lambda p: p.name)
def test_every_committed_release_notes_file_is_publishable(path: Path) -> None:
    tag = path.name.removesuffix("-release-notes.md")
    if "-" in tag.removeprefix("v"):
        pytest.skip("prerelease notes are not published as GA bodies")
    release_body(tag)
