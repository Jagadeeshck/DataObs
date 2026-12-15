"""O4: the non-dry team-0-release-candidate.yml refuses when the SHA already has qualifying producer runs."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from scripts.release import dispatch_beta_certification as dispatch

ROOT = Path(__file__).parents[2]
SHA = "0eb9a72744db43363db02e01e3878fd676cd326e"
REPO = "Jagadeeshck/DataObs"


def fake_gh(existing: dict[str, list[dict]], calls: list[tuple]):
    def gh(*args, retries=3):
        calls.append(args)
        if args[0].startswith(f"repos/{REPO}/actions/workflows/"):
            workflow = args[0].split("/workflows/")[1].split("/runs")[0]
            assert "event=workflow_dispatch" in args[0] and f"head_sha={SHA}" in args[0] and "status=success" in args[0]
            return {"workflow_runs": existing.get(workflow, [])}
        raise AssertionError(args)

    return gh


def test_existing_producer_runs_are_reported_per_workflow(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(
        dispatch, "gh", fake_gh({"a.yml": [{"id": 7, "head_sha": SHA}, {"id": 8, "head_sha": "b" * 40}]}, calls)
    )
    assert dispatch.existing_producer_runs(REPO, ["a.yml", "b.yml"], SHA) == ["a.yml#7"]
    assert dispatch.existing_producer_runs(REPO, ["b.yml"], SHA) == []


def run_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *extra: str) -> int:
    argv = [
        "x",
        "--manifest",
        str(ROOT / "docs/release/beta-1-certification-manifest.yaml"),
        "--repository",
        REPO,
        "--target-sha",
        SHA,
        "--ref",
        "main",
        "--output",
        str(tmp_path / "out.json"),
        *extra,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    return dispatch.main()


def test_non_dry_refuses_before_any_dispatch_when_producer_runs_exist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple] = []
    workflows = sorted(
        {
            e["workflow"]
            for e in yaml.safe_load((ROOT / "docs/release/beta-1-certification-manifest.yaml").read_text())[
                "capabilities"
            ]
            if e["mandatory_for_beta"]
        }
    )
    monkeypatch.setattr(dispatch, "gh", fake_gh({workflows[0]: [{"id": 1, "head_sha": SHA}]}, calls))
    with pytest.raises(SystemExit, match="refusing to dispatch"):
        run_main(monkeypatch, tmp_path)
    assert not any("--method" in call for call in calls) and not (tmp_path / "out.json").exists()
    with pytest.raises(SystemExit, match="refusing to dispatch"):
        run_main(monkeypatch, tmp_path, "--check-existing-only")


def test_check_existing_only_passes_without_runs_and_dispatches_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(dispatch, "gh", fake_gh({}, calls))
    assert run_main(monkeypatch, tmp_path, "--check-existing-only") == 0
    assert calls and not any("--method" in call for call in calls) and not (tmp_path / "out.json").exists()


def test_dry_run_plan_is_unaffected_by_existing_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(dispatch, "gh", fake_gh({}, calls))
    assert run_main(monkeypatch, tmp_path, "--dry-run") == 0 and calls == []


def test_workflow_runs_the_guard_in_the_read_only_job_before_any_publish() -> None:
    doc = yaml.safe_load((ROOT / ".github/workflows/team-0-release-candidate.yml").read_text())
    certify = doc["jobs"]["certify"]
    guard = next(s for s in certify["steps"] if s.get("name", "").startswith("Refuse non-dry"))
    assert guard["if"] == "${{ !inputs.dry_run }}" and "--check-existing-only" in guard["run"]
    assert certify["permissions"] == {"contents": "read", "actions": "read"}
    assert (
        "certify" in doc["jobs"]["dispatch-producers"]["needs"]
        and "certify" in doc["jobs"]["publish-sign-verify"]["needs"]
    )


def test_docs_state_the_chart_and_candidate_workflow_decisions() -> None:
    process = (ROOT / "docs/release/team-0-release-process.md").read_text()
    prerequisites = (ROOT / "docs/release/publication-prerequisites.md").read_text()
    for text in (process, prerequisites):
        assert "not part of the v1.0.0" in text.lower() and "team-0-release-candidate.yml" in text
    assert "staged_chart" in process and "Actions Write" in prerequisites and "must not exist yet" in prerequisites
