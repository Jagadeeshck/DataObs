"""Static contract of the hosted upgrade certification workflow (the run itself is hosted-only)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.release import verify_upgrade_certification as vuc

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
PATH = WORKFLOWS / vuc.WORKFLOW_FILE
TEXT = PATH.read_text()
DOC = yaml.safe_load(TEXT)
TRIGGERS = DOC.get("on", DOC.get(True))


def test_dispatch_only_with_exactly_four_inputs() -> None:
    assert set(TRIGGERS) == {"workflow_dispatch"}
    assert set(TRIGGERS["workflow_dispatch"]["inputs"]) == {
        "target_sha",
        "candidate_version",
        "platform_run_id",
        "source_version",
    }
    assert TRIGGERS["workflow_dispatch"]["inputs"]["source_version"]["default"] == "1.0.1"
    assert all(i["required"] is True for i in TRIGGERS["workflow_dispatch"]["inputs"].values())
    assert DOC["name"] == vuc.WORKFLOW_NAME
    assert DOC["concurrency"] == {
        "group": "team-0-upgrade-${{ inputs.candidate_version }}",
        "cancel-in-progress": False,
    }
    assert DOC["permissions"] == {"contents": "read"}


def test_no_write_oidc_or_environment_anywhere() -> None:
    assert set(DOC["jobs"]) == {"identity", "upgrade", "verify", "emit"}
    for name, job in DOC["jobs"].items():
        perms = job.get("permissions", {})
        assert "packages" not in perms or perms["packages"] == "read", name
        assert "id-token" not in perms and "environment" not in job, name
        assert all(v in {"read"} for v in perms.values()), name
    assert DOC["jobs"]["upgrade"]["permissions"]["packages"] == "read"
    assert "packages: write" not in TEXT and "id-token" not in TEXT and "environment:" not in TEXT
    assert not any("continue-on-error" in s for j in DOC["jobs"].values() for s in j["steps"])


def test_github_token_is_the_only_secret() -> None:
    assert set(re.findall(r"\bsecrets\.([A-Za-z_]\w*)", TEXT)) == {"GITHUB_TOKEN"}
    assert not re.findall(r"\bvars\.\w+", TEXT)


def test_every_action_is_already_used_elsewhere_at_the_same_version() -> None:
    other = "\n".join(p.read_text() for p in WORKFLOWS.glob("*.yml") if p.name != vuc.WORKFLOW_FILE)
    for job in DOC["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert f"uses: {step['uses']}" in other, step["uses"]


def test_every_checkout_uses_the_target_sha() -> None:
    for name, job in DOC["jobs"].items():
        checkouts = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout")]
        assert len(checkouts) == 1, name
        assert checkouts[0]["with"]["ref"] == "${{ inputs.target_sha }}", name


def test_platform_artifacts_are_downloaded_from_the_platform_run_only() -> None:
    for job in DOC["jobs"].values():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/download-artifact") and "run-id" in step["with"]:
                assert step["with"]["name"] == "team-0-first-supported-platform-supply-chain"
                assert step["with"]["run-id"] == "${{ inputs.platform_run_id }}"
                assert step["with"]["github-token"] == "${{ secrets.GITHUB_TOKEN }}"
    assert DOC["jobs"]["verify"]["needs"] == ["identity", "upgrade"] and DOC["jobs"]["emit"]["needs"] == ["verify"]


def test_enforce_step_phases_equal_the_phases_the_builder_requires() -> None:
    enforce = next(
        s for s in DOC["jobs"]["upgrade"]["steps"] if str(s.get("name", "")).startswith("Enforce phase results")
    )
    match = re.search(r"for phase in ([\w -]+); do", enforce["run"])
    assert match and tuple(match.group(1).split()) == vuc.REQUIRED_PHASES
    names = [s.get("name", "") for s in DOC["jobs"]["upgrade"]["steps"]]
    for phase in vuc.REQUIRED_PHASES:
        assert f"Phase {phase}" in names
    live = [s for s in DOC["jobs"]["upgrade"]["steps"] if "live_phase.sh" in s.get("run", "")]
    assert {s["if"] for s in live} == {"always()"}


def test_registry_credentials_are_passed_only_to_the_upgrade_phase() -> None:
    holders = [
        (n, s.get("name"))
        for n, j in DOC["jobs"].items()
        for s in j["steps"]
        if "REGISTRY_PASSWORD" in str(s.get("env", {}))
    ]
    assert holders == [("upgrade", "Phase upgrade-from-release")]


def test_output_artifacts_and_failure_semantics() -> None:
    uploads = {
        s["with"]["name"]: s["with"]["retention-days"]
        for j in DOC["jobs"].values()
        for s in j["steps"]
        if str(s.get("uses", "")).startswith("actions/upload-artifact")
    }
    assert uploads["team-0-upgrade-certification-v1-evidence"] == 90 and vuc.ARTIFACT in uploads
    assert "certify" in TEXT and "set -Eeuo pipefail" in TEXT
    assert "gh workflow run team-0-upgrade-certification-v1.yml --ref main" in TEXT


def test_not_in_the_release_manifest() -> None:
    manifest = (
        (ROOT / "docs/release/beta-1-certification-manifest.yaml").read_text()
        if (ROOT / "docs/release/beta-1-certification-manifest.yaml").exists()
        else ""
    )
    assert vuc.WORKFLOW_FILE not in manifest
