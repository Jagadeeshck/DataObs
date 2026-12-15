#!/usr/bin/env python3
"""Derive the restart/smoke/upgrade/rollback harness reports from exact-SHA hosted supported-platform evidence.

The non-dry ``beta-1-release-candidate.yml`` certify job used to run ``kind_smoke_test.sh`` and
``helm_upgrade_test.sh`` against secrets that cannot be file paths and a Kind cluster plus Elasticsearch it never
provisioned. The hosted ``team-0-first-supported-platform-release-v1`` run already installs the exact staged, signed
digests on Kind with TLS Elasticsearch and Keycloak and records every check. This script selects that run's evidence
for the target SHA through the same fail-closed selection as release authorization (one successful ``workflow_dispatch``
run, one unexpired artifact, matching checksums, hosted and independently verified, local evidence rejected) and then
requires named checks of the install, k8s, browser, upgrade and restore-drill phases to have executed and passed.

Only then are ``deployment-smoke-report.json`` and ``upgrade-rollback-report.json`` written. Any missing run, missing
phase, missing check, failed or skipped check is a non-zero exit and writes nothing. The check names below are a
contract with ``scripts/platform_certification/upgrade_phase.sh``.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.phases import validate_phase
from scripts.release.select_producer_evidence import (
    PLATFORM_ARTIFACT,
    PLATFORM_FILE,
    PLATFORM_WORKFLOW,
    SHA,
    SelectionError,
    _download,
    _list,
    _safe_members,
    load_platform,
    select_artifact,
    select_run,
)

SMOKE_FILE = "deployment-smoke-report.json"
UPGRADE_FILE = "upgrade-rollback-report.json"
COMPONENTS = ("api", "console", "quality-worker", "pathway-worker", "kafka-observer")

SMOKE_CHECKS: dict[str, tuple[str, ...]] = {
    "install": (
        "overlay renders from staged digests",
        "helm install with migration hook reaches ready",
        "migration job succeeded",
        *(f"deployment {c} available" for c in COMPONENTS),
        "api readyz via service proxy",
    ),
    "k8s": (
        "all running containers ready",
        "every expected component has a running pod",
        "running image digests equal staged digests",
        "deployments available",
        "helm release deployed",
    ),
    "browser": ("console reachable through port-forward", "API reachable through port-forward"),
}
UPGRADE_CHECKS: dict[str, tuple[str, ...]] = {
    "upgrade": (
        "helm upgrade to the same chart version rolls out",
        "helm revision advanced by one",
        "migration job for the new revision succeeded",
        "old api pod replaced",
        *(f"deployment {c} available after upgrade" for c in COMPONENTS),
        "running image digests unchanged",
        "rolling restart of every workload completes",
        "pre-restart workload pods replaced",
        *(f"deployment {c} available after restart" for c in COMPONENTS),
        "running image digests unchanged after restart",
        "helm rollback to the pre-upgrade revision succeeds",
        "helm revision advanced by one after rollback",
        "helm release deployed after rollback",
        *(f"deployment {c} available after rollback" for c in COMPONENTS),
        "running image digests unchanged after rollback",
    ),
    "restore-drill": ("reinstalled API is ready and migrations are ready on the restored data",),
}
SCOPE = (
    "same-version upgrade, rolling restart and Kubernetes-resource rollback; Elasticsearch migrations are not reversed"
)


def _phase_document(members: Mapping[str, bytes], phase: str, target_sha: str, run_id: str) -> dict[str, Any]:
    name = f"phase-{phase}.json"
    if name not in members:
        raise SelectionError(f"phase_missing:{phase}")
    document = json.loads(members[name])
    errors = validate_phase(document, phase=phase, target_sha=target_sha)
    if errors:
        raise SelectionError(f"phase_invalid:{phase}:{'; '.join(errors)}")
    if document.get("status") != "pass" or document.get("skipped") != 0 or not document.get("executed_tests"):
        raise SelectionError(f"phase_not_an_executed_pass:{phase}")
    if str(document.get("run_id")) != run_id:
        raise SelectionError(f"phase_run_id_mismatch:{phase}")
    return document


def _require(document: Mapping[str, Any], phase: str, names: tuple[str, ...]) -> list[str]:
    states = {c["name"]: c["state"] for c in document.get("checks", []) if isinstance(c, dict)}
    missing = [n for n in names if n not in states]
    if missing:
        raise SelectionError(f"check_missing:{phase}:{missing[0]}")
    bad = [n for n in names if states[n] != "pass"]
    if bad:
        raise SelectionError(f"check_not_pass:{phase}:{bad[0]}")
    return list(names)


def derive_reports(zip_bytes: bytes, *, repository: str, target_sha: str, run: Mapping[str, Any]) -> dict[str, dict]:
    """Return {report file: document} or raise SelectionError. Never returns a partial result."""
    platform = load_platform(zip_bytes, target_sha=target_sha, run=run)
    try:
        members = _safe_members(zipfile.ZipFile(io.BytesIO(zip_bytes)))
    except zipfile.BadZipFile as error:
        raise SelectionError("invalid_archive") from error
    run_id = str(run["id"])
    base = {
        "schema_version": "1.0",
        "repository": repository,
        "producer_sha": target_sha,
        "evidence_class": "hosted",
        "source": "team-0-first-supported-platform-release-v1",
        "source_workflow_run_id": run_id,
        "platform": platform["platform"],
        "kubernetes_version": platform["kubernetes_version"],
        "elasticsearch_version": platform.get("elasticsearch_version"),
        "image_digests": platform.get("image_digests"),
        "redaction_status": "passed",
        "status": "pass",
    }
    reports: dict[str, dict] = {}
    for file, requirements, label in ((SMOKE_FILE, SMOKE_CHECKS, "smoke"), (UPGRADE_FILE, UPGRADE_CHECKS, "upgrade")):
        checks: dict[str, list[str]] = {}
        digests: dict[str, str] = {}
        for phase, names in requirements.items():
            document = _phase_document(members, phase, target_sha, run_id)
            checks[phase] = _require(document, phase, names)
            digests[phase] = (platform.get("checksums") or {}).get(f"phase-{phase}.json", "")
        reports[file] = {
            **base,
            "bounded_harness": "scripts/platform_certification (hosted supported-platform phases)",
            "category": label,
            "scope": SCOPE,
            "required_checks": checks,
            "phase_checksums": digests,
        }
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if not SHA.fullmatch(args.target_sha):
        parser.error("--target-sha must be an exact lowercase 40-character commit SHA")
    token = os.getenv("GH_TOKEN")
    if not token:
        parser.error("GH_TOKEN is required")
    base = f"https://api.github.com/repos/{args.repository}"
    try:
        runs, artifacts = _list(base, PLATFORM_WORKFLOW, PLATFORM_ARTIFACT, args.target_sha, token)
        run = select_run(runs, repository=args.repository, workflow_file=PLATFORM_WORKFLOW, target_sha=args.target_sha)
        artifact = select_artifact(artifacts, run.get("id"), PLATFORM_ARTIFACT)
        reports = derive_reports(
            _download(artifact["archive_download_url"], token),
            repository=args.repository,
            target_sha=args.target_sha,
            run=run,
        )
        args.output_dir.mkdir(parents=True, exist_ok=True)
        for name, document in reports.items():
            with (args.output_dir / name).open("x", encoding="utf-8") as handle:  # never overwrite stale evidence
                handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
    except (SelectionError, FileExistsError, ValueError, OSError, KeyError) as error:
        print(f"::error::hosted harness evidence not available: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"derived {', '.join(sorted(reports))} from {PLATFORM_FILE} of run {run['id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
