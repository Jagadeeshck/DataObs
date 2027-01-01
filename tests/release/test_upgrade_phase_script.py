"""Static contract of the hosted upgrade-from-release phase script. The behaviour itself is hosted-only."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/platform_certification/upgrade_from_release_phase.sh"
TEXT = SCRIPT.read_text()

# Contract with scripts/release/build_upgrade_certification.py (REQUIRED_CHECKS there must equal these names).
CORE_CHECKS = [
    "source chart tag resolves to the pinned digest",
    "source image signatures verify",
    "predecessor pull-secret workaround applied to the default ServiceAccount",
    "source chart package digest equals the pinned digest",
    "released chart installs and reaches ready",
    "source migration job complete",
    "running image digests equal the pinned source digests",
    "helm upgrade from the released version to the candidate rolls out",
    "helm revision advanced by one after the upgrade",
    "migration job for the new revision succeeded",
    "running image digests equal the candidate staged digests",
    "helm rollback to the released revision succeeds",
    "running image digests equal the pinned source digests after rollback",
    "helm re-upgrade to the candidate rolls out",
    "running image digests equal the candidate staged digests after the re-upgrade",
]


def test_script_parses_and_is_strict() -> None:
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
    assert "set -uo pipefail" in TEXT
    assert "phase_begin upgrade-from-release" in TEXT and TEXT.rstrip().endswith("phase_end")


def test_every_contract_check_name_is_present() -> None:
    for name in CORE_CHECKS:
        assert f'"{name}"' in TEXT, name
    for component in ("api", "console", "quality-worker", "pathway-worker", "kafka-observer"):
        assert "source image ${component} tag resolves to the pinned digest" in TEXT
    assert "deployment ${c} available $1" in TEXT


def test_no_check_is_swallowed() -> None:
    for number, line in enumerate(TEXT.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        if "run_check" in line:
            assert "|| true" not in line and "||true" not in line, f"line {number}: check result swallowed"
    assert "continue-on-error" not in TEXT


def test_no_insecure_flags_and_no_secret_echo() -> None:
    for needle in ("curl -k", "--insecure", "verifyCertificates=false", "--plain-http", "set -x", "set -o xtrace"):
        assert needle not in TEXT, needle
    assert not re.search(r"echo[^\n]*REGISTRY_PASSWORD", TEXT)
    # the password only travels on stdin (or into the masked docker-registry secret), never on a command line of its own
    assert TEXT.count("--password-stdin") == 2
    assert 'mask "$REGISTRY_PASSWORD"' in TEXT


def test_uses_the_pinned_source_and_the_release_signer_policy() -> None:
    assert "docs/release/upgrade-sources/v1.0.2.json" in TEXT
    assert "verify-registry" in TEXT and "--signatures" in TEXT
    # identity constants live in promote_images.py and are reused by upgrade_source.verify_registry, never restated here
    assert "certificate-identity" not in TEXT and "token.actions.githubusercontent.com" not in TEXT
    src = (ROOT / "scripts/release/upgrade_source.py").read_text()
    assert "promo._verify_signed" in src and "certificate-identity" not in src


def test_candidate_is_the_repo_chart_and_source_is_the_released_package() -> None:
    assert '"$PHASE_ROOT/helm/dataobs"' in TEXT
    assert 'helm pull "oci://${chart_repo}" --version "$src_version"' in TEXT
    assert "${TARGET_SHA}" in TEXT


def test_every_script_still_listed_for_mask_scan() -> None:
    assert SCRIPT in sorted((ROOT / "scripts/platform_certification").glob("*.sh"))


def test_upgrade_keycloak_registers_the_same_console_origin_as_the_live_checks() -> None:
    """Regression for upgrade run 50044089228: without CONSOLE_ORIGIN the realm registered the default origin and
    every Authorization Code login in the oidc, tenant and token-claims phases failed with invalid_redirect_uri."""
    import yaml

    from scripts.platform_certification.live_checks import REDIRECT_URI

    origin = REDIRECT_URI.split("/auth/")[0]
    for name in ("team-0-upgrade-certification-v1.yml", "team-0-first-supported-platform-release-v1.yml"):
        wf = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
        steps = [
            s for job in wf["jobs"].values() for s in job.get("steps", []) if "start_keycloak.sh" in s.get("run", "")
        ]
        assert steps, name
        assert all(s.get("env", {}).get("CONSOLE_ORIGIN") == origin for s in steps), name


def _checks() -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r'^run_check "([^"]+)" (.*)$', TEXT, re.M)}


def test_migration_job_checks_are_bound_to_the_revision_job_not_the_label() -> None:
    """A label-only wait is satisfied by an older revision's Job (v1.0.3: the hook never ran on upgrade, yet it passed)."""
    checks = _checks()
    assert checks["source migration job complete"] == 'migration_job_succeeded "$rev_source" "$source_chain"'
    assert (
        checks["migration job for the new revision succeeded"] == 'migration_job_succeeded "$rev_after" "$SUPPLY_CHAIN"'
    )
    assert (
        checks["migration job for the re-upgrade revision succeeded"]
        == 'migration_job_succeeded "$rev_final" "$SUPPLY_CHAIN"'
    )
    for number, line in enumerate(TEXT.splitlines(), 1):
        if not line.lstrip().startswith("#"):
            assert "component=migration" not in line, f"line {number}: label-only migration job selection"


def test_migration_job_helper_requires_existence_api_digest_and_completion() -> None:
    body = TEXT[TEXT.index("migration_job_name()") : TEXT.index('run_check "released chart installs')]
    assert "-dataobs-migration-" in body and '"$rel"' in body
    assert 'get "job/${job}"' in body and "|| {" in body  # absent Job fails
    assert "migration_job_image_is" in body and 'image.endswith("@" + digest)' in body and '["api"]' in body
    assert '--for=condition=complete "job/${job}"' in body


def test_migration_job_name_matches_the_chart_template() -> None:
    chart = (ROOT / "helm/dataobs/templates/migration-job.yaml").read_text()
    helpers = (ROOT / "helm/dataobs/templates/_helpers.tpl").read_text()
    assert 'name: {{ include "dataobs.fullname" . }}-migration-{{ .Release.Revision }}' in chart
    assert 'printf "%s-%s" .Release.Name (include "dataobs.name" .)' in helpers
    assert "-dataobs-migration-" in TEXT
