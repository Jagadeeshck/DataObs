#!/usr/bin/env python3
"""Separate-job verifier for the first supported-platform run.

Re-reads the artifacts produced by the stage/sign and install jobs, recomputes every phase checksum, re-runs
``cosign verify`` against the registry, and compares the digests observed running in the cluster with the staged
digests. It writes ``verification.json``; ``status`` is ``pass`` only when no failure was recorded.
This is separate-job verification, not verification by a separate organization.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess  # noqa: S404
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.phases import validate_phase
from scripts.platform_certification.supply_chain import REQUIRED_COMPONENTS
from scripts.platform_certification.supply_chain import validate as validate_supply_chain
from scripts.release.local_evidence import MARKER_FILE, reject_local_evidence

SCHEMA_VERSION = "1.0"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
MANDATORY_PHASES = (
    "install",
    "upgrade",
    "oidc",
    "token-claims",
    "hosted-tls",
    "tenant",
    "network-policy",
    "audit-redaction",
    "audit-coverage",
    "support-bundle",
    "telemetry-leak",
    "iam-governance",
    "route-authz",
    "privileged-access",
    "browser",
    "backup-restore",
    "restore-drill",
    "k8s",
)
SUPPLY_CHAIN_FILE = "supply-chain.json"
MIGRATION_FILE = "migration.json"
K8S_REPORT_FILE = "kubernetes-report.json"
VERIFICATION_FILE = "verification.json"

CosignRunner = Callable[[list[str]], bool]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def phase_file(phase: str) -> str:
    return f"phase-{phase}.json"


def member_files() -> list[str]:
    """Inputs (besides the verification result) that the producer binds with checksums."""
    return [SUPPLY_CHAIN_FILE, MIGRATION_FILE, K8S_REPORT_FILE, *[phase_file(p) for p in MANDATORY_PHASES]]


def run_cosign(args: list[str]) -> bool:
    """Run cosign and return True only on exit code 0. A missing or unrunnable cosign is a failed verification."""
    try:
        return subprocess.run(["cosign", *args], check=False, capture_output=True).returncode == 0  # noqa: S603,S607
    except OSError as error:  # FileNotFoundError is an OSError: cosign not installed or not executable
        raise CosignUnavailableError(f"cosign unavailable: {error.__class__.__name__}") from error


class CosignUnavailableError(RuntimeError):
    """The cosign binary could not be executed; verification cannot succeed."""


def _load(path: Path, failures: list[str], label: str) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        failures.append(f"{label}: missing or not valid JSON")
        return None


def _cosign_failures(supply: Mapping[str, Any], cosign: CosignRunner) -> list[str]:
    failures: list[str] = []
    identity = str(supply.get("certificate_identity", ""))
    base = ["--certificate-identity", identity, "--certificate-oidc-issuer", OIDC_ISSUER]
    refs = [(str(c.get("component")), str(c.get("image"))) for c in supply.get("components", []) if isinstance(c, dict)]
    chart = supply.get("chart")
    if isinstance(chart, dict):
        refs.append(("chart", str(chart.get("image"))))
    for name, ref in refs:
        if not cosign(["verify", ref, *base]):
            failures.append(f"{name}: cosign verify failed")
    for name, ref in refs:
        if name == "chart":
            continue
        for kind in ("cyclonedx", "slsaprovenance"):
            if not cosign(["verify-attestation", ref, "--type", kind, *base]):
                failures.append(f"{name}: cosign verify-attestation {kind} failed")
    return failures


def _local_evidence_failures(files: Mapping[str, Path], directories: tuple[Path, ...]) -> list[str]:
    """Reject any input that is, or sits beside, local-Docker non-evidence (never hosted exact-SHA evidence)."""
    failures: list[str] = []
    for directory in directories:
        if (directory / MARKER_FILE).exists():
            failures.append(f"local evidence: {MARKER_FILE} present in {directory.name}")
    for name, path in files.items():
        try:
            reject_local_evidence(json.loads(path.read_text()), name)
        except ValueError as error:
            if "local non-evidence" in str(error):
                failures.append(f"local evidence: {error}")
        except OSError:
            continue
    return failures


def _running_digest_failures(report: Mapping[str, Any], supply: Mapping[str, Any]) -> list[str]:
    failures: list[str] = []
    staged = {c["component"]: c["digest"] for c in supply.get("components", []) if isinstance(c, dict)}
    seen: set[str] = set()
    for pod in report.get("pods", []):
        component = pod.get("component")
        if component not in staged:
            continue
        seen.add(component)
        for container in pod.get("containers", []):
            if container.get("image_id_digest") != staged[component]:
                failures.append(f"{component}: running digest differs from staged digest")
    for component in sorted(set(staged) - seen):
        failures.append(f"{component}: no running pod observed")
    if report.get("expected_digests") != staged:
        failures.append("kubernetes report expected digests differ from staged digests")
    return failures


def verify(
    *,
    supply_dir: Path,
    install_dir: Path,
    target_sha: str,
    run_id: str,
    cosign: CosignRunner = run_cosign,
) -> dict[str, Any]:
    """Return the verification document. ``supply_dir`` holds supply-chain.json and migration.json."""
    failures: list[str] = []
    files = {
        SUPPLY_CHAIN_FILE: supply_dir / SUPPLY_CHAIN_FILE,
        MIGRATION_FILE: supply_dir / MIGRATION_FILE,
        K8S_REPORT_FILE: install_dir / K8S_REPORT_FILE,
        **{phase_file(p): install_dir / phase_file(p) for p in MANDATORY_PHASES},
    }
    checksums: dict[str, str] = {}
    for name, path in files.items():
        if path.is_file():
            checksums[name] = sha256_file(path)
        else:
            failures.append(f"{name}: missing")
    failures += _local_evidence_failures(files, (supply_dir, install_dir))
    supply = _load(files[SUPPLY_CHAIN_FILE], failures, SUPPLY_CHAIN_FILE) if SUPPLY_CHAIN_FILE in checksums else None
    migration = _load(files[MIGRATION_FILE], failures, MIGRATION_FILE) if MIGRATION_FILE in checksums else None
    report = _load(files[K8S_REPORT_FILE], failures, K8S_REPORT_FILE) if K8S_REPORT_FILE in checksums else None

    if isinstance(supply, dict):
        failures += [
            f"supply-chain: {e}" for e in validate_supply_chain(supply, require_pass=True, require_final_chart=True)
        ]
        if supply.get("status") != "pass":
            failures.append("supply-chain: status is not pass")
        if supply.get("exact_sha") != target_sha:
            failures.append("supply-chain: exact_sha mismatch")
        if str(supply.get("workflow_run_id")) != run_id:
            failures.append("supply-chain: workflow_run_id mismatch")
        names = {c.get("component") for c in supply.get("components", []) if isinstance(c, dict)}
        if not set(REQUIRED_COMPONENTS) <= names:
            failures.append("supply-chain: required components missing")
        if not failures:
            try:
                failures += _cosign_failures(supply, cosign)
            except (CosignUnavailableError, OSError) as error:
                failures.append(f"cosign unavailable: signatures and attestations were not verified ({error})")

    terminal = migration.get("terminal_migration") if isinstance(migration, dict) else None
    if not terminal:
        failures.append("migration identity missing")

    for phase in MANDATORY_PHASES:
        if phase_file(phase) not in checksums:
            continue
        document = _load(files[phase_file(phase)], failures, phase_file(phase))
        if document is None:
            continue
        errors = validate_phase(document, phase=phase, target_sha=target_sha)
        failures += [f"phase {phase}: {e}" for e in errors]
        if not errors:
            if document["status"] != "pass" or document["skipped"] != 0 or not document["executed_tests"]:
                failures.append(f"phase {phase}: not an executed pass")
            if str(document["run_id"]) != run_id:
                failures.append(f"phase {phase}: run_id mismatch")

    if isinstance(report, dict) and isinstance(supply, dict):
        failures += _running_digest_failures(report, supply)
        if terminal and report.get("terminal_migration") != terminal:
            failures.append("kubernetes report terminal migration differs from the audited migration")
        if not str((report.get("kubernetes") or {}).get("git_version", "")).strip():
            failures.append("kubernetes version missing")

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "fail" if failures else "pass",
        "exact_sha": target_sha,
        "workflow_run_id": run_id,
        "verifier": "scripts/release/verify_supported_platform.py",
        "verification_scope": "separate-job",
        "failures": failures,
        "input_checksums": checksums,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supply-dir", required=True, type=Path)
    parser.add_argument("--install-dir", required=True, type=Path)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    result = verify(
        supply_dir=args.supply_dir, install_dir=args.install_dir, target_sha=args.target_sha, run_id=args.run_id
    )
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for failure in result["failures"]:
        print(f"ERROR: {failure}", file=sys.stderr)
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
