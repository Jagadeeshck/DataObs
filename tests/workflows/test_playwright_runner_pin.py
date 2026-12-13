"""Playwright has no Chromium build for Ubuntu 26.04 (ubuntu-latest); browser-installing jobs must pin a runner."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
PLATFORM = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"


def _jobs(path: Path) -> dict:
    return (yaml.safe_load(path.read_text()) or {}).get("jobs") or {}


def _installs_browsers(job: dict) -> bool:
    return any("playwright install" in str(step.get("run", "")) for step in job.get("steps") or [])


def test_jobs_installing_playwright_browsers_do_not_use_ubuntu_latest():
    offenders = [
        f"{path.name}:{name}"
        for path in WORKFLOWS
        for name, job in _jobs(path).items()
        if isinstance(job, dict) and _installs_browsers(job) and "latest" in str(job.get("runs-on", ""))
    ]
    assert offenders == []


def test_at_least_one_browser_job_is_checked():
    assert any(_installs_browsers(j) for p in WORKFLOWS for j in _jobs(p).values() if isinstance(j, dict))


def test_platform_workflow_uses_one_pinned_runner_image():
    runners = {str(job.get("runs-on")) for job in _jobs(PLATFORM).values()}
    assert runners == {"ubuntu-24.04"}


def test_privileged_access_job_installs_ci_tooling():
    wf = ROOT / ".github/workflows/team-0-privileged-access-credential-lifecycle-v1.yml"
    runs = " ".join(str(s.get("run", "")) for s in _jobs(wf)["static-and-unit"]["steps"])
    assert "-r requirements-ci.txt" in runs
    assert runs.index("requirements-ci.txt") < runs.index("ruff check")
