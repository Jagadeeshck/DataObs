"""The active readiness view says GO only for a supported profile with complete release-commit evidence."""

import copy

import pytest
import yaml

from scripts.release import render_current_production_readiness as r

FULL = yaml.safe_load((r.ROOT / "docs/release/supported-platform-matrix.yaml").read_text())
# One profile at a time, so mutating it decides the outcome.
MATRIX = {**FULL, "supported": FULL["supported"][:1]}


def test_every_recorded_profile_has_complete_release_commit_evidence():
    assert r.released_profiles(FULL) == FULL["supported"] and len(FULL["supported"]) >= 1


def test_committed_view_is_synchronized():
    assert (r.ROOT / "docs/release/current-production-readiness.md").read_text() == r.render()


def test_released_profile_renders_go_with_its_evidence():
    entry = MATRIX["supported"][0]
    assert r.released_profiles(MATRIX) == [entry]
    assert r._decision(MATRIX).startswith(f"**GO** for {MATRIX['supported'][0]['release']['tag']}")
    assert entry["evidence_sha"] in r._platforms(MATRIX)


@pytest.mark.parametrize(
    "path,value",
    [
        (("certification_status",), "pending_release_commit_hosted_run"),
        (("evidence_sha",), None),
        (("evidence_sha",), "d3e7ed49"),
        (("evidence_sha",), "Z" * 40),
        (("evidence_workflow_run_id",), None),
        (("release", "decision"), "NO_GO"),
        (("release", "tag"), None),
        (("release", "release_workflow_run_id"), None),
    ],
)
def test_incomplete_evidence_never_renders_go(path, value):
    matrix = copy.deepcopy(MATRIX)
    target = matrix["supported"][0]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert r.released_profiles(matrix) == []
    assert r._decision(matrix) == "**NO_GO**"
    assert r._platforms(matrix) == "none (`supported: []`)"


def test_empty_matrix_is_no_go():
    assert r._decision({"supported": []}) == "**NO_GO**"
