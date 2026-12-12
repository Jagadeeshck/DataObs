#!/usr/bin/env python3
"""Emit ``supported-platform.json`` for the first supported-platform run.

Runs only after ``verify_supported_platform.py`` passed. The document is ``pass`` only when the verification result
is a pass bound to the same SHA and run, every input checksum still matches, and every mandatory phase executed,
none skipped and all passed. In every other case a ``fail`` document is written with the reasons and the exit code
is non-zero; this script never writes ``pass`` otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.phases import validate_phase
from scripts.release.local_evidence import LOCAL_MARKERS, MARKER_FILE
from scripts.release.verify_supported_platform import (
    K8S_REPORT_FILE,
    MANDATORY_PHASES,
    MIGRATION_FILE,
    SUPPLY_CHAIN_FILE,
    VERIFICATION_FILE,
    member_files,
    phase_file,
    sha256_file,
)

SCHEMA_VERSION = "1.0"
OUTPUT_FILE = "supported-platform.json"
INFRASTRUCTURE_CLASS = "ephemeral-ci"
LIMITS = ["single-node", "small-capacity", "non-ha", "same-version-upgrade-only", "bounded-dr-restore-drill"]


def _read(path: Path, reasons: list[str]) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        reasons.append(f"{path.name}: missing or not valid JSON")
        return None


def _stage(output_dir: Path, supply_dir: Path, install_dir: Path, verification: Path) -> None:
    sources = {
        SUPPLY_CHAIN_FILE: supply_dir / SUPPLY_CHAIN_FILE,
        MIGRATION_FILE: supply_dir / MIGRATION_FILE,
        K8S_REPORT_FILE: install_dir / K8S_REPORT_FILE,
        **{phase_file(p): install_dir / phase_file(p) for p in MANDATORY_PHASES},
        VERIFICATION_FILE: verification,
    }
    for name, source in sources.items():
        if source.is_file():
            shutil.copyfile(source, output_dir / name)


def is_local_mode(*directories: Path) -> bool:
    """True under the local runner (DATAOBS_LOCAL_PLATFORM=1) or when any input directory carries the local marker."""
    return os.environ.get("DATAOBS_LOCAL_PLATFORM") == "1" or any((d / MARKER_FILE).exists() for d in directories)


def build(*, output_dir: Path, target_sha: str, run_id: str, run_attempt: str, local: bool = False) -> dict[str, Any]:
    """Evaluate the staged members in ``output_dir`` and return the document (never mutates members).

    ``local`` marks the document itself as local non-evidence (``evidence_class: local_docker`` plus LOCAL_MARKERS),
    consistent with the runner's rewrite in ``scripts/ci/local_platform.py``. Hosted output is unchanged.
    """
    reasons: list[str] = []
    verification = _read(output_dir / VERIFICATION_FILE, reasons)
    supply = _read(output_dir / SUPPLY_CHAIN_FILE, reasons)
    report = _read(output_dir / K8S_REPORT_FILE, reasons)
    migration = _read(output_dir / MIGRATION_FILE, reasons)
    checksums: dict[str, str] = {}
    for name in [*member_files(), VERIFICATION_FILE]:
        if (output_dir / name).is_file():
            checksums[name] = sha256_file(output_dir / name)
        else:
            reasons.append(f"{name}: missing")

    if isinstance(verification, dict):
        if verification.get("status") != "pass" or verification.get("failures"):
            reasons.append("verification did not pass")
        if verification.get("exact_sha") != target_sha or str(verification.get("workflow_run_id")) != run_id:
            reasons.append("verification is bound to a different SHA or run")
        recorded = verification.get("input_checksums")
        if not isinstance(recorded, dict) or any(checksums.get(n) != recorded.get(n) for n in member_files()):
            reasons.append("input checksum differs from the verified checksum")

    phases: dict[str, dict[str, Any]] = {}
    for phase in MANDATORY_PHASES:
        document = _read(output_dir / phase_file(phase), reasons)
        if not isinstance(document, dict):
            continue
        errors = validate_phase(document, phase=phase, target_sha=target_sha)
        reasons += [f"phase {phase}: {e}" for e in errors]
        if document.get("status") != "pass" or document.get("skipped") != 0 or not document.get("executed_tests"):
            reasons.append(f"phase {phase}: not an executed pass")
        if str(document.get("run_id")) != run_id:
            reasons.append(f"phase {phase}: run_id mismatch")
        phases[phase] = {
            "status": document.get("status"),
            "executed_tests": document.get("executed_tests"),
            "skipped": document.get("skipped"),
        }

    kubernetes_version = ""
    images: dict[str, str] = {}
    chart_digest = ""
    candidate_version = ""
    if isinstance(supply, dict):
        if supply.get("exact_sha") != target_sha or str(supply.get("workflow_run_id")) != run_id:
            reasons.append("supply chain is bound to a different SHA or run")
        images = {c["component"]: c["digest"] for c in supply.get("components", []) if isinstance(c, dict)}
        chart_digest = str((supply.get("chart") or {}).get("digest", ""))
        candidate_version = str(supply.get("candidate_version", ""))
    if isinstance(report, dict):
        kubernetes_version = str((report.get("kubernetes") or {}).get("git_version", "")).strip()
    if not kubernetes_version:
        reasons.append("kubernetes version missing")
    terminal = migration.get("terminal_migration") if isinstance(migration, dict) else None
    if not terminal or (isinstance(report, dict) and report.get("terminal_migration") != terminal):
        reasons.append("terminal migration missing or differs from the observed cluster")

    passed = not reasons
    document = {
        "schema_version": SCHEMA_VERSION,
        "exact_sha": target_sha,
        "workflow_run_id": run_id,
        "workflow_run_attempt": run_attempt,
        "status": "pass" if passed else "fail",
        "evidence_class": LOCAL_MARKERS["environment_class"] if local else "hosted",
        "independently_verified": passed,
        "verification_scope": "separate-job",
        "platform": f"kind-{kubernetes_version.lstrip('v') or 'unknown'} + external-es-9.5.7 + keycloak, "
        + ("local Docker (non-evidence)" if local else "ephemeral GitHub-hosted"),
        "kubernetes_version": kubernetes_version,
        "infrastructure_class": INFRASTRUCTURE_CLASS,
        "known_limits": LIMITS,
        "candidate_version": candidate_version,
        "terminal_migration": terminal,
        "elasticsearch_version": "9.5.7",
        "chart_digest": chart_digest,
        "image_digests": images,
        "images": [{"component": name, "digest": images[name]} for name in sorted(images)],
        "phases": phases,
        "failure_reasons": reasons,
        "checksums": {name: digest for name, digest in checksums.items() if name != OUTPUT_FILE},
    }
    if local:
        document.update(LOCAL_MARKERS)
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supply-dir", required=True, type=Path)
    parser.add_argument("--install-dir", required=True, type=Path)
    parser.add_argument("--verification", required=True, type=Path)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _stage(args.output_dir, args.supply_dir, args.install_dir, args.verification)
    document = build(
        output_dir=args.output_dir,
        target_sha=args.target_sha,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        local=is_local_mode(args.supply_dir, args.install_dir, args.verification.parent),
    )
    (args.output_dir / OUTPUT_FILE).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    for reason in document["failure_reasons"]:
        print(f"ERROR: {reason}", file=sys.stderr)
    return 0 if document["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
