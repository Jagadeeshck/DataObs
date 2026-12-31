#!/usr/bin/env python3
"""Build the upgrade identity record and the final ``upgrade-certification.json``.

``certify`` runs only after ``verify_upgrade_certification.py`` passed. It writes ``status: pass`` only when the
verification is a pass bound to the same SHA, platform run and workflow run and every input checksum still matches.
Otherwise it writes ``status: fail`` with the reasons and exits non-zero. It never emits GO or ``supported``; a
predecessor is recorded later by ``record_upgrade_predecessor.py`` from this verified document.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.release import upgrade_source
from scripts.release import verify_upgrade_certification as vuc
from scripts.release.local_evidence import LOCAL_MARKERS, MARKER_FILE

ROOT = Path(__file__).resolve().parents[2]
ROLLBACK_APPLICATION_ONLY = "application_only_no_migration_change"
ROLLBACK_BLOCKED_BY_MIGRATION = "blocked_by_migration"
ROLLBACK_UNVALIDATED = "unvalidated"
LIMITS = [
    "kind-single-node",
    "ephemeral-ci",
    "external-elasticsearch-9.5.7",
    "single-source-version",
    "rollback-of-kubernetes-resources-only",
    "forward-only-paths-record-no-rollback",
]


def build_identity(
    *, target_sha: str, source_path: Path, chart_path: Path, migration: dict[str, Any]
) -> dict[str, Any]:
    chart = yaml.safe_load(chart_path.read_text())
    return {
        "schema_version": vuc.SCHEMA_VERSION,
        "target_sha": target_sha,
        "terminal_migration": migration.get("terminal_migration"),
        "migration_count": migration.get("migration_count"),
        **(
            {"ordered_migration_ids": migration["ordered_migration_ids"]}
            if "ordered_migration_ids" in migration
            else {}
        ),
        "registry_checksum": migration.get("registry_checksum"),
        "chart_version": str(chart["version"]),
        "chart_app_version": str(chart["appVersion"]),
        "source_file_sha256": vuc.sha256_file(source_path),
    }


def _passed(doc: dict[str, Any] | None, name: str) -> bool:
    return bool(doc) and any(c.get("name") == name and c.get("state") == "pass" for c in doc.get("checks", []))


def _rollback_class(established: bool, migrations_unchanged: bool) -> str:
    """A forward-only path (additive migrations ran) is blocked by the migrations: the previous release does not know
    the stored ids and reports not ready, so application-only rollback is never claimed for it."""
    if not established:
        return ROLLBACK_UNVALIDATED
    return ROLLBACK_APPLICATION_ONLY if migrations_unchanged else ROLLBACK_BLOCKED_BY_MIGRATION


def build(
    *,
    input_dir: Path,
    verification_path: Path,
    source: dict[str, Any],
    target_sha: str,
    platform_run_id: str,
    workflow: dict[str, str],
    local: bool = False,
) -> dict[str, Any]:
    reasons: list[str] = []
    try:
        verification = json.loads(verification_path.read_text())
    except (OSError, ValueError):
        verification, reasons = {}, ["verification missing or not valid JSON"]
    if verification:
        if verification.get("status") != "pass" or verification.get("failures"):
            reasons.append("verification did not pass")
        if (
            verification.get("exact_sha") != target_sha
            or str(verification.get("platform_run_id")) != platform_run_id
            or str(verification.get("workflow_run_id")) != workflow["run_id"]
            or str(verification.get("workflow_run_attempt")) != workflow["run_attempt"]
        ):
            reasons.append("verification is bound to a different sha, platform run or workflow run")
    recorded = verification.get("input_checksums") if verification else None
    if not isinstance(recorded, dict) or not recorded:
        reasons.append("verification has no input checksums")
        recorded = {}
    docs: dict[str, dict[str, Any]] = {}
    for name in recorded:
        found = sorted(input_dir.rglob(name))
        if len(found) != 1 or vuc.sha256_file(found[0]) != recorded[name]:
            reasons.append(f"{name}: input differs from the verified checksum")
            continue
        docs[name] = json.loads(found[0].read_text())
    for required in (vuc.SUPPLY_CHAIN_FILE, vuc.IDENTITY_FILE, *[f"phase-{p}.json" for p in vuc.REQUIRED_PHASES]):
        if required not in docs:
            reasons.append(f"{required}: missing from the verified inputs")
    if any(input_dir.rglob(MARKER_FILE)):
        reasons.append("local non-evidence marker present")
    supply = docs.get(vuc.SUPPLY_CHAIN_FILE, {})
    identity = docs.get(vuc.IDENTITY_FILE, {})
    upgrade = docs.get(f"phase-{vuc.UPGRADE_PHASE}.json", {})
    details = upgrade.get("details", {}) if isinstance(upgrade.get("details"), dict) else {}
    migrations_ok = bool(details) and not vuc.migration_stage_failures(details, identity)
    migrations_unchanged = migrations_ok and details.get("terminal_migration_before") == identity.get(
        "terminal_migration"
    )
    applied_by_upgrade = details.get("migrations_applied_by_upgrade") if migrations_ok else None
    forward_only = migrations_ok and not migrations_unchanged
    labels = vuc.LABELS[:1] if forward_only else vuc.LABELS  # a forward-only path has no rollback or re-upgrade label
    object_equal = all(_passed(upgrade, f"seed object unchanged {label}") for label in labels)
    denied = _passed(upgrade, "seed object denied to another tenant before the upgrade") and all(
        _passed(upgrade, f"seed object denied to another tenant {label}") for label in labels
    )
    if forward_only:
        # Recorded, never a pass: every rollback and re-upgrade stage check must be explicitly not_applicable.
        states = {c.get("name"): c.get("state") for c in upgrade.get("checks", []) if isinstance(c, dict)}
        rollback_ok = all(states.get(n) == vuc.NOT_APPLICABLE for n in vuc.forward_only_not_applicable_checks())
    else:
        rollback_ok = (
            all(
                _passed(upgrade, n)
                for n in (
                    "helm rollback to the released revision succeeds",
                    "running image digests equal the pinned source digests after rollback",
                    "seed object unchanged after-rollback",
                )
            )
            and migrations_ok
        )
    if not (migrations_ok and object_equal and denied):
        reasons.append("retention, cross-tenant or migration facts are not all established")
    passed = not reasons
    candidate = {c["component"]: c for c in supply.get("components", []) if isinstance(c, dict)}
    document: dict[str, Any] = {
        "schema_version": vuc.SCHEMA_VERSION,
        "kind": vuc.KIND,
        "status": "pass" if passed else "fail",
        "evidence_class": LOCAL_MARKERS["environment_class"] if local else "hosted",
        "independently_verified": passed,
        "verification_scope": "separate-job",
        "source": {
            "version": source["version"],
            "release_tag": source["release_tag"],
            "source_commit": source["source_commit"],
            "manifest_asset_sha256": source["release_manifest_asset_sha256"],
            "chart_digest": source["chart"]["digest"],
            "images": [{"component": i["component"], "digest": i["digest"]} for i in source["images"]],
        },
        "target": {
            "version": identity.get("chart_version"),
            "sha": target_sha,
            "candidate_version": supply.get("candidate_version"),
            "platform_run_id": platform_run_id,
            "images": [
                {"component": c, "digest": candidate[c].get("digest")} for c in sorted(candidate) if c in vuc.COMPONENTS
            ],
            "chart_digest": (supply.get("chart") or {}).get("digest"),
            "signature_verified": bool(candidate)
            and all(r.get("signature_verification") == "verified" for r in candidate.values()),
        },
        "migrations": {
            "terminal_before": details.get("terminal_migration_before"),
            "terminal_after": details.get("terminal_migration_after"),
            "terminal_at_sha": identity.get("terminal_migration"),
            "unchanged": migrations_unchanged,
            "additive_forward_only": migrations_ok and not migrations_unchanged,
            "applied_by_upgrade": applied_by_upgrade if isinstance(applied_by_upgrade, list) else [],
        },
        "retention": {"object_hash_equal": object_equal, "cross_tenant_denied_before_and_after": denied},
        "rollback": {
            "classification": _rollback_class(rollback_ok and passed, migrations_unchanged),
            "stages": {
                "rollback": vuc.NOT_APPLICABLE if forward_only else "executed",
                "reupgrade": vuc.NOT_APPLICABLE if forward_only else "executed",
            },
        },
        "phases": {
            p: {
                "status": docs.get(f"phase-{p}.json", {}).get("status"),
                "executed_tests": docs.get(f"phase-{p}.json", {}).get("executed_tests"),
                "skipped": docs.get(f"phase-{p}.json", {}).get("skipped"),
            }
            for p in vuc.REQUIRED_PHASES
        },
        "known_limits": LIMITS,
        "workflow": {
            "name": workflow["name"],
            "file": vuc.WORKFLOW_FILE,
            "run_id": workflow["run_id"],
            "run_attempt": workflow["run_attempt"],
            "sha": workflow["sha"],
            "event": workflow["event"],
        },
        "verification_sha256": vuc.sha256_file(verification_path) if verification_path.is_file() else None,
        "checksums": recorded,
        "failure_reasons": reasons,
    }
    if local:
        document.update(LOCAL_MARKERS)
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    ident = sub.add_parser("identity")
    ident.add_argument("--target-sha", required=True)
    ident.add_argument("--source", type=Path, default=ROOT / "docs/release/upgrade-sources/v1.0.1.json")
    ident.add_argument("--chart", type=Path, default=ROOT / "helm/dataobs/Chart.yaml")
    ident.add_argument("--migration", required=True, type=Path, help="output of current_terminal_migration.py --json")
    ident.add_argument("--output", required=True, type=Path)
    cert = sub.add_parser("certify")
    cert.add_argument("--input-dir", required=True, type=Path)
    cert.add_argument("--verification", required=True, type=Path)
    cert.add_argument("--source", type=Path, default=ROOT / "docs/release/upgrade-sources/v1.0.1.json")
    cert.add_argument("--target-sha", required=True)
    cert.add_argument("--platform-run-id", required=True)
    cert.add_argument("--workflow-name", required=True)
    cert.add_argument("--run-id", required=True)
    cert.add_argument("--run-attempt", required=True)
    cert.add_argument("--workflow-sha", required=True)
    cert.add_argument("--event", required=True)
    cert.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "identity":
        identity = build_identity(
            target_sha=args.target_sha,
            source_path=args.source,
            chart_path=args.chart,
            migration=json.loads(args.migration.read_text()),
        )
        args.output.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n")
        return 0
    try:
        source = upgrade_source.load(args.source)
    except upgrade_source.SourceError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    import os

    local = os.environ.get("DATAOBS_LOCAL_PLATFORM") == "1" or any(args.input_dir.rglob(MARKER_FILE))
    document = build(
        input_dir=args.input_dir,
        verification_path=args.verification,
        source=source,
        target_sha=args.target_sha,
        platform_run_id=args.platform_run_id,
        workflow={
            "name": args.workflow_name,
            "run_id": args.run_id,
            "run_attempt": args.run_attempt,
            "sha": args.workflow_sha,
            "event": args.event,
        },
        local=local,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / vuc.OUTPUT_FILE).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    for reason in document["failure_reasons"]:
        print(f"ERROR: {reason}", file=sys.stderr)
    return 0 if document["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
