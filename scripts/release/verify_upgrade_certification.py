#!/usr/bin/env python3
"""Separate-job verifier for the pinned released source -> candidate in-place upgrade certification.

Re-reads the artifacts of the install job (phase documents), the supported-platform producer (``supply-chain.json``),
the identity job (``upgrade-identity.json``) and the platform run record, recomputes every phase checksum and binds
everything to one exact SHA, run and pinned source. It fails closed and only ever writes ``status: pass|fail`` plus
its facts: it never emits GO, ``supported`` or any release authority.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.phases import validate_phase
from scripts.platform_certification.supply_chain import REQUIRED_COMPONENTS
from scripts.platform_certification.supply_chain import validate as validate_supply_chain
from scripts.release import upgrade_source
from scripts.release.local_evidence import MARKER_FILE, local_evidence_reasons
from scripts.release.select_producer_evidence import PLATFORM_WORKFLOW, SelectionError, select_run

SCHEMA_VERSION = "1.0"
KIND = "upgrade-certification"
WORKFLOW_FILE = "team-0-upgrade-certification-v1.yml"
WORKFLOW_NAME = "Team 0 upgrade certification v1"
ARTIFACT = "team-0-upgrade-certification-v1-evidence"
UPGRADE_PHASE = "upgrade-from-release"
REQUIRED_PHASES = (UPGRADE_PHASE, "oidc", "token-claims", "tenant")
SUPPLY_CHAIN_FILE = "supply-chain.json"
IDENTITY_FILE = "upgrade-identity.json"
VERIFICATION_FILE = "upgrade-verification.json"
OUTPUT_FILE = "upgrade-certification.json"
COMPONENTS = tuple(sorted(REQUIRED_COMPONENTS))
LABELS = ("after-upgrade", "after-rollback", "after-reupgrade")
DEPLOYMENT_STAGES = ("on the released version", "after the upgrade", "after rollback", "after the re-upgrade")
DETAIL_KEYS = (
    "source_version",
    "target_version",
    "target_sha",
    "source_digests",
    "candidate_digests",
    "chart_digest_source",
    "revision_before",
    "revision_after",
    "revision_after_rollback",
    "revision_after_reupgrade",
    "terminal_migration_before",
    "terminal_migration_after",
    "terminal_migration_after_rollback",
    "terminal_migration_after_reupgrade",
    "scope",
)


NOT_APPLICABLE = "not_applicable"
ROLLBACK_LABEL, REUPGRADE_LABEL = "after-rollback", "after-reupgrade"
ROLLBACK_STAGE_DETAILS = (
    "revision_after_rollback",
    "revision_after_reupgrade",
    "terminal_migration_after_rollback",
    "terminal_migration_after_reupgrade",
)
FORWARD_ONLY_STAGE_MESSAGE = "forward-only upgrade must record no rollback or re-upgrade revision or terminal migration"
_ROLLBACK_STAGE_CHECKS = (
    "helm rollback to the released revision succeeds",
    "helm revision advanced by one after rollback",
    "running image digests equal the pinned source digests after rollback",
    "helm re-upgrade to the candidate rolls out",
    "helm revision advanced by one after the re-upgrade",
    "running image digests equal the candidate staged digests after the re-upgrade",
)


def forward_only_not_applicable_checks() -> list[str]:
    """Checks of the rollback and re-upgrade stages. A forward-only path (additive migrations move the stored
    terminal) records each of them as ``not_applicable``; every other path requires ``pass``."""
    names = list(_ROLLBACK_STAGE_CHECKS)
    names += [f"deployment {c} available {s}" for c in COMPONENTS for s in ("after rollback", "after the re-upgrade")]
    for label in (ROLLBACK_LABEL, REUPGRADE_LABEL):
        names += [
            f"tokens obtained {label}",
            f"seed object unchanged {label}",
            f"seed object denied to another tenant {label}",
            f"additive forward migrations only {label}",
            f"index document counts not lower {label}",
            f"health endpoints ready {label}",
        ]
    return names


def is_forward_only(details: dict[str, Any], identity: dict[str, Any]) -> bool:
    """True when the upgrade applied additive migrations: the stored terminal before differs from the target terminal."""
    return details.get("terminal_migration_before") != identity.get("terminal_migration")


def required_checks() -> list[str]:
    """Check names that must be recorded as ``pass`` by upgrade_from_release_phase.sh and upgrade_checks.py."""
    names = [
        "source chart tag resolves to the pinned digest",
        *[f"source image {c} tag resolves to the pinned digest" for c in COMPONENTS],
        "source image signatures verify",
        "predecessor pull-secret workaround applied to the default ServiceAccount",
        "source chart pulled from the registry",
        "source chart package digest equals the pinned digest",
        "source chart version and appVersion equal the pinned package metadata",
        "source release differs from the candidate in at least one image",
        "released chart installs and reaches ready",
        "source migration job complete",
        "source api readyz via service proxy",
        "running image digests equal the pinned source digests",
        "seed object created through the API by the tenant administrator",
        "seed object readable by its tenant before the upgrade",
        "seed object denied to another tenant before the upgrade",
        "applied migrations and index document counts recorded before the upgrade",
        "helm upgrade from the released version to the candidate rolls out",
        "helm revision advanced by one after the upgrade",
        "migration job for the new revision succeeded",
        "pods of changed images replaced",
        "running image digests equal the candidate staged digests",
        "api readyz via service proxy after the upgrade",
        "helm rollback to the released revision succeeds",
        "helm revision advanced by one after rollback",
        "running image digests equal the pinned source digests after rollback",
        "helm re-upgrade to the candidate rolls out",
        "helm revision advanced by one after the re-upgrade",
        "running image digests equal the candidate staged digests after the re-upgrade",
    ]
    names += [f"deployment {c} available {stage}" for c in COMPONENTS for stage in DEPLOYMENT_STAGES]
    for label in LABELS:
        names += [
            f"tokens obtained {label}",
            f"seed object unchanged {label}",
            f"seed object denied to another tenant {label}",
            f"additive forward migrations only {label}",
            f"index document counts not lower {label}",
            f"health endpoints ready {label}",
        ]
    return names


STAGE_MESSAGE = "terminal migration changed or differs from the registry terminal at the target sha"
AFTER_STAGES = ("terminal_migration_after", "terminal_migration_after_rollback", "terminal_migration_after_reupgrade")


def migration_stage_failures(details: dict[str, Any], identity: dict[str, Any]) -> list[str]:
    """Additive forward migrations only: after upgrade, rollback and re-upgrade the terminal is the target registry
    terminal (Elasticsearch migrations are not reversed); the terminal before is that terminal or a strict registry-order
    ancestor of it. Without the registry order in the identity only the same-terminal upgrade can pass."""
    terminal = identity.get("terminal_migration")
    ordered = identity.get("ordered_migration_ids")
    failures: list[str] = []
    before = details.get("terminal_migration_before")
    if before != terminal and terminal:
        # Forward-only: the target terminal is required after the upgrade; rollback and re-upgrade never ran.
        if details.get("terminal_migration_after") != terminal:
            failures.append(STAGE_MESSAGE)
        if any(details.get(k) is not None for k in ROLLBACK_STAGE_DETAILS):
            failures.append(FORWARD_ONLY_STAGE_MESSAGE)
    elif not terminal or any(details.get(k) != terminal for k in AFTER_STAGES):
        failures.append(STAGE_MESSAGE)
    if ordered is not None:
        if (
            not isinstance(ordered, list)
            or not ordered
            or len(set(ordered)) != len(ordered)
            or not all(isinstance(i, str) for i in ordered)
            or ordered[-1] != terminal
        ):
            failures.append("identity migration order is invalid or does not end at the terminal migration")
        elif before != terminal and before not in ordered[:-1]:
            failures.append(
                "terminal migration before the upgrade is neither the registry terminal nor one of its ancestors"
            )
    elif before != terminal:
        failures.append(STAGE_MESSAGE)
    applied = details.get("migrations_applied_by_upgrade")
    if applied is not None and (not isinstance(applied, list) or bool(applied) != (before != terminal)):
        failures.append("migrations applied by the upgrade are inconsistent with the terminal before and after")
    return list(dict.fromkeys(failures))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unique(root: Path, name: str, failures: list[str]) -> Path | None:
    found = sorted(p for p in root.rglob(name) if p.is_file())
    if len(found) != 1:
        failures.append(f"{name}: expected exactly one file, found {len(found)}")
        return None
    return found[0]


def _load(path: Path | None, failures: list[str]) -> Any:
    if path is None:
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        failures.append(f"{path.name}: not valid JSON")
        return None


def base_version(candidate: str) -> str:
    return candidate.split("-", 1)[0]


def verify(
    *,
    input_dir: Path,
    target_sha: str,
    platform_run_id: str,
    repository: str,
    platform_run: Mapping[str, Any],
    source: Mapping[str, Any],
    source_sha256: str,
    workflow: Mapping[str, str],
) -> dict[str, Any]:
    """Return the verification document. ``workflow`` has name, run_id, run_attempt, sha and event of this run."""
    failures: list[str] = []
    checksums: dict[str, str] = {}

    # --- this run ---------------------------------------------------------------------------------------------
    if workflow.get("event") != "workflow_dispatch":
        failures.append(f"workflow event is {workflow.get('event')!r}, not workflow_dispatch")
    if workflow.get("name") != WORKFLOW_NAME:
        failures.append("workflow name is not the upgrade certification workflow")
    if workflow.get("sha") != target_sha:
        failures.append("workflow run sha differs from the target sha")
    run_id, run_attempt = str(workflow.get("run_id", "")), str(workflow.get("run_attempt", ""))
    if not run_id.isdigit() or not run_attempt.isdigit():
        failures.append("workflow run id or attempt missing")
    if len(target_sha) != 40 or any(c not in "0123456789abcdef" for c in target_sha):
        failures.append("target sha is not a 40-hex SHA")

    # --- platform producer run (same selection rule as select_producer_evidence) -------------------------------
    try:
        selected = select_run(
            [platform_run], repository=repository, workflow_file=PLATFORM_WORKFLOW, target_sha=target_sha
        )
        if str(selected.get("id")) != platform_run_id:
            failures.append("platform run id differs from the requested run")
    except SelectionError as error:
        failures.append(f"platform run not qualifying: {error}")

    # --- files: each must exist exactly once --------------------------------------------------------------------
    files: dict[str, Path | None] = {n: _unique(input_dir, n, failures) for n in (SUPPLY_CHAIN_FILE, IDENTITY_FILE)}
    phase_paths = {p: _unique(input_dir, f"phase-{p}.json", failures) for p in REQUIRED_PHASES}
    if any(input_dir.rglob(MARKER_FILE)):
        failures.append("local non-evidence marker present in the evidence tree")
    for name, path in {**files, **{f"phase-{p}.json": q for p, q in phase_paths.items()}}.items():
        if path is not None:
            checksums[name] = sha256_file(path)
    supply, identity = _load(files[SUPPLY_CHAIN_FILE], failures), _load(files[IDENTITY_FILE], failures)
    documents = {p: _load(path, failures) for p, path in phase_paths.items()}
    for label, doc in (("supply-chain", supply), ("identity", identity), *documents.items()):
        if doc is not None:
            failures += [f"{label}: {r}" for r in local_evidence_reasons(doc)]

    # --- identity -----------------------------------------------------------------------------------------------
    terminal = None
    target_version = None
    if isinstance(identity, dict):
        if identity.get("target_sha") != target_sha:
            failures.append("identity is bound to a different sha")
        terminal = identity.get("terminal_migration")
        target_version = identity.get("chart_version")
        if not terminal or not target_version or identity.get("chart_app_version") != target_version:
            failures.append("identity lacks terminal migration or consistent chart version")
        if identity.get("source_file_sha256") != source_sha256:
            failures.append("identity source file differs from the pinned source")

    # --- candidate supply chain (produced and verified by the platform run) ---------------------------------------
    candidate: dict[str, str] = {}
    candidate_version = ""
    if isinstance(supply, dict):
        failures += [f"supply-chain: {e}" for e in validate_supply_chain(supply, require_pass=True)]
        if supply.get("exact_sha") != target_sha or str(supply.get("workflow_run_id")) != platform_run_id:
            failures.append("supply chain is bound to a different sha or platform run")
        candidate = {c["component"]: c["digest"] for c in supply.get("components", []) if isinstance(c, dict)}
        candidate_version = str(supply.get("candidate_version", ""))
        if target_version and base_version(candidate_version) != target_version:
            failures.append("candidate version does not match the chart version at the target sha")

    # --- phases -------------------------------------------------------------------------------------------------
    for phase in REQUIRED_PHASES:
        doc = documents[phase]
        if not isinstance(doc, dict):
            continue
        failures += [f"phase {phase}: {e}" for e in validate_phase(doc, phase=phase, target_sha=target_sha)]
        if (
            doc.get("status") != "pass"
            or doc.get("skipped") != 0
            or not doc.get("executed_tests")
            or doc.get("failed_tests")
        ):
            failures.append(f"phase {phase}: not an executed pass")
        if str(doc.get("run_id")) != run_id or str(doc.get("run_attempt")) != run_attempt:
            failures.append(f"phase {phase}: run id or attempt differs from this run")

    details: dict[str, Any] = {}
    upgrade = documents[UPGRADE_PHASE]
    if isinstance(upgrade, dict):
        states = {c["name"]: c["state"] for c in upgrade.get("checks", []) if isinstance(c, dict)}
        duplicates = len(upgrade.get("checks", [])) != len(states)
        if duplicates:
            failures.append(f"phase {UPGRADE_PHASE}: duplicate check names")
        details = upgrade.get("details") if isinstance(upgrade.get("details"), dict) else {}
        forward = is_forward_only(details, identity if isinstance(identity, dict) else {})
        not_applicable = set(forward_only_not_applicable_checks()) if forward else set()
        for name in required_checks():
            expected = NOT_APPLICABLE if name in not_applicable else "pass"
            if states.get(name) != expected:
                failures.append(
                    f"phase {UPGRADE_PHASE}: required check {name!r} is {states.get(name, 'missing')}, expected {expected}"
                )
        for name, state in states.items():
            if state == NOT_APPLICABLE and name not in not_applicable:
                failures.append(f"phase {UPGRADE_PHASE}: check {name!r} is not_applicable outside a forward-only path")
        missing = [k for k in DETAIL_KEYS if k not in details]
        if missing:
            failures.append(f"phase {UPGRADE_PHASE}: details missing {', '.join(missing)}")
    pinned = {i["component"]: i["digest"] for i in source["images"]}
    if details:
        if details.get("source_version") != source["version"]:
            failures.append("source version differs from the pinned source")
        if details.get("source_digests") != pinned:
            failures.append("source image digests differ from the pinned source")
        if details.get("chart_digest_source") != source["chart"]["digest"]:
            failures.append("source chart digest differs from the pinned source")
        if candidate and details.get("candidate_digests") != candidate:
            failures.append("candidate digests differ from the platform supply chain")
        if candidate and all(candidate.get(c) == pinned.get(c) for c in COMPONENTS):
            failures.append("candidate digests equal the source digests: nothing was upgraded")
        if target_version and details.get("target_version") != target_version:
            failures.append("target version differs from the chart version at the target sha")
        if details.get("target_sha") != target_sha:
            failures.append("phase details are bound to a different sha")
        failures += migration_stage_failures(details, identity if isinstance(identity, dict) else {})
        forward = is_forward_only(details, identity if isinstance(identity, dict) else {})
        keys = ["revision_before", "revision_after"]
        keys += [] if forward else ["revision_after_rollback", "revision_after_reupgrade"]
        revisions = [details.get(k) for k in keys]
        if not all(isinstance(r, int) for r in revisions) or revisions != [revisions[0] + i for i in range(len(keys))]:
            failures.append("helm revisions are not consecutive")

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "upgrade-verification",
        "status": "fail" if failures else "pass",
        "failures": failures,
        "exact_sha": target_sha,
        "platform_run_id": platform_run_id,
        "workflow_run_id": run_id,
        "workflow_run_attempt": run_attempt,
        "input_checksums": checksums,
        "verification_scope": "separate-job",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--platform-run-id", required=True)
    parser.add_argument("--platform-run", required=True, type=Path, help="GitHub API run JSON of the platform run")
    parser.add_argument("--repository", required=True)
    parser.add_argument(
        "--source", type=Path, default=Path(__file__).resolve().parents[2] / "docs/release/upgrade-sources/v1.0.2.json"
    )
    parser.add_argument("--workflow-name", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--run-attempt", required=True)
    parser.add_argument("--workflow-sha", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        source = upgrade_source.load(args.source)
        source_sha256 = sha256_file(args.source)
        platform_run = json.loads(args.platform_run.read_text())
    except (upgrade_source.SourceError, OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    document = verify(
        input_dir=args.input_dir,
        target_sha=args.target_sha,
        platform_run_id=args.platform_run_id,
        repository=args.repository,
        platform_run=platform_run,
        source=source,
        source_sha256=source_sha256,
        workflow={
            "name": args.workflow_name,
            "run_id": args.run_id,
            "run_attempt": args.run_attempt,
            "sha": args.workflow_sha,
            "event": args.event,
        },
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    for failure in document["failures"]:
        print(f"ERROR: {failure}", file=sys.stderr)
    return 0 if document["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
