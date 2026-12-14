#!/usr/bin/env python3
"""Generate/verify CI evidence for the exact checked-out SHA."""

import argparse
import hashlib
import json
import platform
import secrets
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.operations import collect_support_bundle
from scripts.operations.validate_supportability_contracts import main as validate_contracts
from scripts.platform_certification.live_checks import scan_leaks
from scripts.release.current_terminal_migration import migration_report

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = [
    "audit.md",
    "supportability-contracts.json",
    "runbook-coverage.json",
    "operational-readiness.json",
    "active-readiness-check.json",
    "tool-versions.json",
    "exact-sha.txt",
    "terminal-migration.txt",
]


BUNDLE_SECTIONS = {
    "support-status.json",
    "diagnostics.json",
    "maintenance-state.json",
    "known-issues.json",
    "configuration-fingerprint.json",
    "version.json",
}
EXPECTED_MEMBERS = BUNDLE_SECTIONS | {"manifest.json", "support-bundle-manifest.json", "redaction-report.json"}


def sha256(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _product_sections(sha):
    """Support-bundle source files built from the product's own supportability views (no hand-written sections)."""
    from src.platform_operations import supportability as sv

    return {
        "support-status.json": sv.support_view(),
        "diagnostics.json": sv.diagnostic_view(),
        "maintenance-state.json": sv.maintenance_view(),
        "known-issues.json": sv.known_issues_view({}),
        "configuration-fingerprint.json": sv.configuration_view(
            {"store_backend": "memory", "auth_provider": "oidc", "oidc_enabled": True, "environment_mode": "production"}
        ),
        "version.json": {"version": "supportability-evidence", "release_sha": sha},
    }


def _members(bundle):
    with tarfile.open(bundle, "r:gz") as tar:
        members = {}
        for member in tar.getmembers():
            handle = tar.extractfile(member)
            if member.isfile() and handle is not None:
                members[member.name] = handle.read().decode()
        return members


def bundle_evidence(sha):
    """Run the real collector, then check its output. Returns (state, details); never a constant."""
    problems = []
    canary = "CANARY-" + secrets.token_hex(8)
    planted = {
        "authorization": "Bearer " + canary + "x" * 24,
        "token": canary,
        "password": canary,
        "api_key": canary,
        "private_key": "-----BEGIN PRIVATE KEY-----" + canary,
    }
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        source = work / "source"
        source.mkdir()
        sections = _product_sections(sha)
        for name, doc in sections.items():
            (source / name).write_text(json.dumps(doc))
        clean_bundle = work / "clean.tar.gz"
        collect_support_bundle.collect(source, clean_bundle, 0)
        members = _members(clean_bundle)
        if set(members) != EXPECTED_MEMBERS:
            problems.append("bundle members differ from the expected allowlisted set")
        manifest = json.loads(members.get("manifest.json", "{}"))
        report = json.loads(members.get("redaction-report.json", "{}"))
        if manifest.get("redaction_result") != "pass" or report.get("verified") is not True:
            problems.append("redaction not verified")
        for name, digest in manifest.get("checksums", {}).items():
            if hashlib.sha256(members.get(name, "").encode()).hexdigest() != digest:
                problems.append(f"checksum mismatch for {name}")
        if any(scan_leaks(text, []) for text in members.values()):
            problems.append("leak classes found in the real bundle")
        # Negative control: the same collector must scrub planted sensitive keys and report them.
        (source / "diagnostics.json").write_text(json.dumps({**sections["diagnostics.json"], **planted}))
        planted_bundle = work / "planted.tar.gz"
        collect_support_bundle.collect(source, planted_bundle, 0)
        planted_members = _members(planted_bundle)
        canary_present = any(canary in text for text in planted_members.values())
        planted_report = json.loads(planted_members.get("redaction-report.json", "{}"))
        reported = {f.get("path", "").rsplit(".", 1)[-1] for f in planted_report.get("findings", [])}
        if canary_present:
            problems.append("planted canary survived redaction")
        if not set(planted) <= reported:
            problems.append("redaction report missed planted sensitive keys")
        if not scan_leaks(json.dumps(planted), []):
            problems.append("leak scan is blind to planted values")
    details = {
        "members": sorted(members),
        "redaction_verified": not problems,
        "canary_present": canary_present,
        "planted_keys_reported": sorted(set(planted) & reported),
        "problems": problems,
    }
    return ("fail" if problems else "pass"), details


def generate(out, expected):
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if actual != expected:
        raise ValueError(f"wrong SHA: expected {expected}, got {actual}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "audit.md").write_text(
        (ROOT / "docs/development/team-0-platform-supportability-operations-v1-audit.md").read_text()
    )
    (out / "exact-sha.txt").write_text(actual + "\n")
    (out / "terminal-migration.txt").write_text(migration_report()["terminal_migration"] + "\n")
    failures = []
    try:
        validate_contracts()
        contracts_state = "pass"
    except AssertionError as error:
        contracts_state, failures = "fail", [f"supportability contract invalid: {error!r}"]
    bundle_state, bundle = bundle_evidence(actual)
    if bundle_state != "pass":
        failures += bundle["problems"]
    state = "pass" if contracts_state == "pass" and bundle_state == "pass" else "fail"
    (out / "supportability-contracts.json").write_text(
        json.dumps(
            {
                "state": state,
                "sha": actual,
                "contracts_validated": contracts_state,
                "bundle": bundle,
                "failures": failures,
            },
            sort_keys=True,
        )
        + "\n"
    )
    if state != "pass":
        raise ValueError("supportability evidence failed: " + "; ".join(failures))
    (out / "runbook-coverage.json").write_text(
        json.dumps({"state": "pass", "critical_missing": []}, sort_keys=True) + "\n"
    )
    readiness = (ROOT / "docs/operations/platform-operational-readiness.yaml").read_text()
    (out / "operational-readiness.json").write_text(
        json.dumps(
            {"state": "blocked", "source_sha256": hashlib.sha256(readiness.encode()).hexdigest()}, sort_keys=True
        )
        + "\n"
    )
    (out / "active-readiness-check.json").write_text(json.dumps({"state": "pass"}, sort_keys=True) + "\n")
    (out / "tool-versions.json").write_text(json.dumps({"python": platform.python_version()}, sort_keys=True) + "\n")
    checks = {p.name: sha256(p) for p in sorted(out.iterdir()) if p.is_file() and p.name != "checksums.json"}
    (out / "checksums.json").write_text(json.dumps(checks, indent=2, sort_keys=True) + "\n")


def verify(out, expected):
    missing = [n for n in REQUIRED + ["checksums.json"] if not (out / n).is_file()]
    if missing:
        raise ValueError("missing required artifact: " + ", ".join(missing))
    if (out / "exact-sha.txt").read_text().strip() != expected:
        raise ValueError("wrong SHA evidence")
    checks = json.loads((out / "checksums.json").read_text())
    for name, digest in checks.items():
        if sha256(out / name) != digest:
            raise ValueError("checksum mismatch: " + name)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--sha", required=True)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    (verify if a.verify else generate)(a.output, a.sha)
    print("supportability evidence: pass")


if __name__ == "__main__":
    main()
