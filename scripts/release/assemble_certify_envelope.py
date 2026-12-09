#!/usr/bin/env python3
"""Assemble the certify-job evidence envelope from run-scoped results only.

Every category status is derived from the files the run actually produced. A missing file is
``not_run`` (never ``pass``); a present but invalid file is ``fail``. The overall status is ``pass``
only when the job succeeded and every required category passed. Only files inside ``--evidence-dir``
are inventoried; the repository's committed historical ``evidence/`` tree is never read.
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.certification.check_executed_junit import validate as validate_junit  # noqa: E402
from scripts.certification.validate_backup_restore_evidence import validate as validate_recovery  # noqa: E402
from scripts.certification.write_evidence_envelope import build_envelope  # noqa: E402

JUNIT_CATEGORIES = {
    "security": "security-tests.xml",
    "certification": "certification-tests.xml",
    "release": "release-tests.xml",
}
RECOVERY_CATEGORIES = ("backup", "restore", "tenant-isolation")
HARNESS_CATEGORIES = {"deployment-smoke": "deployment-smoke-report.json", "upgrade-rollback": "upgrade-rollback-report.json"}
REQUIRED = (*JUNIT_CATEGORIES, *RECOVERY_CATEGORIES)
WORKFLOW_FILE = "beta-1-release-candidate.yml"


def _junit_status(path: Path) -> str:
    if not path.is_file():
        return "not_run"
    try:
        validate_junit(path)
    except Exception:  # noqa: BLE001 - any parse/validation problem is a failed category
        return "fail"
    return "pass"


def _recovery_status(directory: Path) -> str:
    junit, report = directory / "backup-restore.xml", directory / "backup-restore.json"
    if not junit.exists() and not report.exists():
        return "not_run"
    try:
        validate_recovery(report, junit)
    except Exception:  # noqa: BLE001
        return "fail"
    return "pass"


def _harness_status(path: Path) -> str:
    if not path.is_file():
        return "not_run"
    try:
        status = json.loads(path.read_text(encoding="utf-8")).get("status")
    except (OSError, ValueError):
        return "fail"
    return {"pass": "pass", "pending": "not_run"}.get(status, "fail")


def category_results(directory: Path) -> dict[str, str]:
    results = {name: _junit_status(directory / file) for name, file in JUNIT_CATEGORIES.items()}
    recovery = _recovery_status(directory)
    results.update({name: recovery for name in RECOVERY_CATEGORIES})
    results.update({name: _harness_status(directory / file) for name, file in HARNESS_CATEGORIES.items()})
    return results


def overall_status(job_status: str, results: dict[str, str]) -> str:
    if job_status != "success" or any(results[name] != "pass" for name in REQUIRED):
        return "fail"
    return "pass"


def _version(command: list[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip() or "unavailable"
    except OSError:
        return "unavailable"


def assemble(args: argparse.Namespace) -> dict[str, object]:
    directory = args.evidence_dir
    if not directory.is_dir():
        raise SystemExit(f"run-scoped evidence directory does not exist: {directory}")
    results = category_results(directory)
    output = directory / "evidence.json"
    versions = {
        "python": platform.python_version(),
        "node": _version(["node", "--version"]),
        "helm": _version(["helm", "version", "--short"]),
    }
    (directory / "environment.json").write_text(json.dumps(versions, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    files = sorted(p for p in directory.rglob("*") if p.is_file() and p != output)
    namespace = SimpleNamespace(
        producer_sha=args.producer_sha,
        test_category=[],
        test_result=[f"{name}={status}" for name, status in results.items()],
        supporting_file=[],
        repository=args.repository,
        workflow_file=WORKFLOW_FILE,
        workflow_run_id=args.workflow_run_id,
        workflow_run_attempt=args.workflow_run_attempt,
        event=args.event,
        tool_version=[f"{key}={value}" for key, value in versions.items()],
        status=overall_status(args.job_status, results),
    )
    envelope = build_envelope(namespace)
    from hashlib import sha256

    envelope["artifact_inventory"] = [
        {"path": p.relative_to(directory).as_posix(), "sha256": sha256(p.read_bytes()).hexdigest()} for p in files
    ]
    output.write_text(json.dumps(envelope, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return envelope


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--producer-sha", required=True)
    parser.add_argument("--workflow-run-id", required=True)
    parser.add_argument("--workflow-run-attempt", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--job-status", required=True, help="GitHub job.status of the certify job")
    envelope = assemble(parser.parse_args())
    print(f"certification envelope status={envelope['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
