"""Static audit of every workflow in the v1.0.0 publication path (secrets, file-path assumptions, tools, permissions).

Dry runs never execute the non-dry branches, so none of these defects was ever hit by a certification run. This module
keeps the publish-only code paths honest without running them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = ROOT / ".github/workflows"
PUBLISH_PATH = (
    "beta-1-release-candidate.yml",
    "release.yml",
    "team-0-release-candidate.yml",
    "team-0-first-supported-platform-release-v1.yml",
)
DOC = (ROOT / "docs/release/publication-prerequisites.md").read_text()
SECRET_REF = re.compile(r"\bsecrets\.([A-Za-z_][A-Za-z0-9_]*)")
VAR_REF = re.compile(r"\bvars\.([A-Za-z_][A-Za-z0-9_]*)")
AUTOMATIC = {"GITHUB_TOKEN"}


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def steps(name: str):
    for job_id, job in load(name)["jobs"].items():
        for step in job.get("steps", []):
            yield job_id, step


@pytest.mark.parametrize("name", PUBLISH_PATH)
def test_every_secret_and_variable_reference_is_automatic_or_documented(name: str) -> None:
    text = (WORKFLOWS / name).read_text()
    for secret in sorted(set(SECRET_REF.findall(text)) - AUTOMATIC):
        assert f"`{secret}`" in DOC and "Required repository secrets" in DOC, f"{name}: undocumented secret {secret}"
    for variable in sorted(set(VAR_REF.findall(text))):
        assert f"`{variable}`" in DOC, f"{name}: undocumented variable {variable}"


def test_publication_path_needs_no_repository_secret_or_variable() -> None:
    """If this changes, the owner must create it: update docs/release/publication-prerequisites.md and this test."""
    found = set()
    for name in PUBLISH_PATH:
        text = (WORKFLOWS / name).read_text()
        found |= {f"secrets.{s}" for s in SECRET_REF.findall(text)} | {f"vars.{v}" for v in VAR_REF.findall(text)}
    assert found == {"secrets.GITHUB_TOKEN"}


FILE_FLAG = r"(?:-f|--values|--kubeconfig|--set-file)"


def secrets_used_as_paths(step: dict) -> list[str]:
    bound = {
        key
        for key, value in (step.get("env") or {}).items()
        if SECRET_REF.search(str(value)) and key.endswith(("VALUES", "FILE", "PATH", "KUBECONFIG"))
    }
    run = step.get("run", "")
    invoked = [(ROOT / s).read_text() for s in re.findall(r"(?:bash|sh)\s+(scripts/[\w./-]+\.sh)", run)]
    bad = []
    for variable in sorted(bound):
        pattern = rf"(?:{FILE_FLAG}|cat|source|test -f)\s+[\"']?\$\{{?{variable}\b"
        used = any(re.search(pattern, body) for body in [run, *invoked])
        written = re.search(rf"(?:printf|echo|cat)[^\n]*\$\{{?{variable}\b[^\n]*>\s*\S+", run)
        if used and not written:
            bad.append(variable)
    return bad


@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_no_secret_is_passed_as_a_file_path(name: str) -> None:
    """A secret is text. Passing it where a file path is required (helm -f "$SECRET") fails on every runner."""
    for job_id, step in steps(name):
        assert secrets_used_as_paths(step) == [], f"{name}:{job_id}: secret used as a file path"


def test_file_path_detector_catches_the_s5_defect_and_accepts_a_written_file() -> None:
    s5 = {
        "env": {"DATAOBS_SMOKE_VALUES": "${{ secrets.DATAOBS_SMOKE_VALUES }}"},
        "run": "bash scripts/deployment/kind_smoke_test.sh | tee /tmp/smoke.log",
    }
    assert secrets_used_as_paths(s5) == ["DATAOBS_SMOKE_VALUES"]
    direct = {"env": {"MY_VALUES": "${{ secrets.X }}"}, "run": 'helm upgrade r c -f "$MY_VALUES"'}
    assert secrets_used_as_paths(direct) == ["MY_VALUES"]
    written = {
        "env": {"MY_VALUES": "${{ secrets.X }}"},
        "run": 'printf "%s" "$MY_VALUES" > /tmp/v.yaml\nhelm upgrade r c -f "$MY_VALUES"',
    }
    assert secrets_used_as_paths(written) == []


def test_deployment_harness_scripts_take_files_and_no_workflow_feeds_them_secrets() -> None:
    for script in ("scripts/deployment/kind_smoke_test.sh", "scripts/deployment/helm_upgrade_test.sh"):
        assert re.search(rf"{FILE_FLAG}\s+\"\$DATAOBS_(SMOKE|UPGRADE)_VALUES\"", (ROOT / script).read_text())
    for path in WORKFLOWS.glob("*.yml"):
        for job_id, step in steps(path.name):
            if re.search(r"kind_smoke_test\.sh|helm_upgrade_test\.sh", step.get("run", "")):
                assert not any(SECRET_REF.search(str(v)) for v in (step.get("env") or {}).values()), (path.name, job_id)


def test_non_dry_certify_consumes_hosted_platform_evidence_and_fails_closed() -> None:
    certify = load("beta-1-release-candidate.yml")["jobs"]["certify"]
    step = next(s for s in certify["steps"] if s.get("name") == "Restart, smoke, upgrade and rollback evidence")
    assert "continue-on-error" not in step
    run = step["run"]
    assert "platform_harness_evidence.py" in run and "DATAOBS_SMOKE_VALUES" not in run and "|| true" not in run
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    # The only exit path of the non-dry branch is the script's own exit status (bash -e semantics, no masking).
    non_dry = run.split("else", 1)[1]
    assert "exit 0" not in non_dry and "||" not in non_dry
    # The non-dry path never falls back to a pending report.
    assert non_dry.count("pending") == 0
    # And certify still fails the job on a failed step: nothing downstream treats it as optional.
    for later in certify["steps"]:
        assert "continue-on-error" not in later


def test_publish_job_is_an_approval_gate_without_registry_access() -> None:
    doc = load("beta-1-release-candidate.yml")
    publish = doc["jobs"]["publish"]
    text = yaml.safe_dump(publish)
    assert publish["environment"] == "beta-release" and publish["if"] == "${{ !inputs.dry_run }}"
    assert publish["permissions"] == {"contents": "read"}
    for forbidden in ("docker/login-action", "docker push", "packages", "id-token", "secrets."):
        assert forbidden not in text
    assert set(publish["needs"]) == {"certify", "build-scan", "assemble-candidate"}


def test_staged_digests_of_a_successful_platform_run_are_retained_for_promotion() -> None:
    cleanup = load("team-0-first-supported-platform-release-v1.yml")["jobs"]["cleanup"]
    assert cleanup["if"] == "${{ always() && needs.emit.result != 'success' }}"
    assert "emit" in cleanup["needs"]


def test_promotion_inputs_are_the_staged_registry_and_release_yml_needs_no_build() -> None:
    release = load("release.yml")
    text = (WORKFLOWS / "release.yml").read_text()
    assert "docker/build-push-action" not in text and "docker build" not in text
    assert (
        load("team-0-first-supported-platform-release-v1.yml")["env"]["STAGING_REGISTRY"]
        == "ghcr.io/jagadeeshck/dataobs-staging"
    )
    assert "dataobs-staging/{component}@" in (ROOT / "scripts/release/promote_images.py").read_text()
    promote = release["jobs"]["promote"]
    assert any("sigstore/cosign-installer" in str(s.get("uses", "")) for s in promote["steps"])
    assert any("setup-buildx-action" in str(s.get("uses", "")) for s in promote["steps"])
    assert any("docker/login-action" in str(s.get("uses", "")) for s in promote["steps"])
    assert any("azure/setup-helm" in str(s.get("uses", "")) for s in promote["steps"])
    assert "build-push-action" not in text


def test_staged_chart_is_packaged_with_final_metadata_and_a_run_scoped_tag() -> None:
    text = (WORKFLOWS / "team-0-first-supported-platform-release-v1.yml").read_text()
    assert "supply_chain final-version" in text or "supply_chain final-version --candidate-version" in text
    assert '--version "$version" --app-version "$version"' in text
    assert '--app-version "$CANDIDATE_VERSION"' not in text and "-run${GITHUB_RUN_ID}" not in text
    assert 'imagetools create --prefer-index=false --tag "${STAGING_REGISTRY}/charts/dataobs:${RUN_TAG}"' in text
    assert "supply_chain check-chart" in text and "supply_chain chart-record" in text
    cleanup = load("team-0-first-supported-platform-release-v1.yml")["jobs"]["cleanup"]
    assert "always()" in str(cleanup["if"])


TOOLS = {"cosign": "sigstore/cosign-installer", "helm": "azure/setup-helm"}


@pytest.mark.parametrize("name", ["team-0-release-candidate.yml", "release.yml"])
def test_cosign_and_helm_are_installed_in_the_job_that_uses_them(name: str) -> None:
    for job_id, job in load(name)["jobs"].items():
        run_text = "\n".join(s.get("run", "") for s in job.get("steps", []))
        uses = " ".join(str(s.get("uses", "")) for s in job.get("steps", []))
        # promote_images.py shells out to cosign and docker buildx.
        if "cosign " in run_text or "promote_images.py" in run_text:
            assert TOOLS["cosign"] in uses, f"{name}:{job_id} runs cosign without installing it"
        if re.search(r"\bhelm (package|push|lint|template)\b", run_text):
            assert TOOLS["helm"] in uses, f"{name}:{job_id} runs helm without installing it"
        if "chart_assertions.sh" in run_text or "write_structural_digest_values.py" in run_text:
            assert "actions/setup-python" in uses and "pip install pyyaml" in run_text + "".join(
                str(s.get("run", "")) for s in job["steps"]
            ), f"{name}:{job_id} needs PyYAML for the chart assertions"


def test_chart_publication_gate_renders_with_the_certified_kubernetes_and_structural_digests() -> None:
    job = load("team-0-release-candidate.yml")["jobs"]["publish-sign-verify"]
    step = next(s for s in job["steps"] if s.get("name") == "Revalidate chart before authentication")
    run = step["run"]
    assert "--kube-version 1.30.0" in run.split("helm template", 1)[1].splitlines()[0]
    assert "write_structural_digest_values.py" in run and "structural-digests.yaml" in run.split("helm template", 1)[1]
    assert run.index("helm lint") < run.index("chart_assertions.sh")


def test_non_dry_dispatch_holds_actions_write_only_in_its_own_job() -> None:
    doc = load("team-0-release-candidate.yml")
    assert doc["permissions"] == {"contents": "read", "actions": "read"}
    assert doc["jobs"]["certify"]["permissions"] == {"contents": "read", "actions": "read"}
    dispatch = doc["jobs"]["dispatch-producers"]
    assert (
        dispatch["permissions"] == {"contents": "read", "actions": "write"}
        and dispatch["if"] == "${{ !inputs.dry_run }}"
    )
    certify_text = yaml.safe_dump(doc["jobs"]["certify"])
    assert "--dry-run" in certify_text and "dispatch_beta_certification.py" in certify_text
    assert "--dry-run" not in yaml.safe_dump(dispatch["steps"])
    publish = doc["jobs"]["publish-sign-verify"]
    assert set(publish["needs"]) == {"certify", "dispatch-producers"}
    assert yaml.safe_dump(doc).count("id-token") == 1


def test_upgrade_phase_records_restart_and_rollback_checks() -> None:
    text = (ROOT / "scripts/platform_certification/upgrade_phase.sh").read_text()
    assert "helm rollback" in text and "rollout restart" in text
    assert (
        text.index('run_check "helm rollback')
        > text.index("rollout restart")
        > text.index('run_check "running image digests unchanged"')
    )
