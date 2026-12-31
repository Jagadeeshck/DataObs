#!/usr/bin/env python3
"""Write and validate ``phase-<name>.json`` results for the platform install-and-certify job.

A phase passes only when at least one check executed, none were skipped and none failed.
A skipped check is never a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
PHASE_RE = re.compile(r"^[a-z][a-z0-9-]*$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# "not_applicable" is a recorded, explicit state for a stage the path cannot execute (a forward-only upgrade has no
# rollback). It is neither executed nor a pass nor a skip; the upgrade verifier decides where it is allowed.
CHECK_STATES = {"pass", "fail", "skip", "not_applicable"}
# GitHub workflow commands (::add-mask::VALUE, ::error::...) must never reach an uploaded artifact: add-mask lines carry
# the secret itself, and a captured copy is not interpreted by the runner anyway.
WORKFLOW_COMMAND_RE = re.compile(r"::[A-Za-z][A-Za-z0-9-]*(?: [^:\s]*)?::\S*")
ADD_MASK_RE = re.compile(r"::add-mask::(\S+)")
# --from-literal=name=VALUE, --docker-password=VALUE and key=value / key: value pairs for credential-like keys.
SECRET_PAIR_RE = re.compile(
    r"(?i)(--from-literal=[\w.-]+=|--docker-password=|"
    r"\b(?:[\w.-]*(?:password|passwd|secret|token|api[_-]?key|encryption[_-]?key|private[_-]?key)[\w.-]*)\s*[=:]\s*)"
    r"[^\s\"',;]+"
)
REDACTED = "***"
MIN_SECRET_LENGTH = 6
REQUIRED_KEYS = {
    "schema_version",
    "phase",
    "status",
    "executed_tests",
    "passed_tests",
    "failed_tests",
    "skipped",
    "checks",
    "started_at",
    "finished_at",
    "target_sha",
    "run_id",
    "run_attempt",
    "details",
    "checksum",
}


def parse_checks(text: str) -> list[dict[str, str]]:
    """Parse ``<state><TAB><name>[<TAB><detail>]`` lines; unknown states are failures, never skips."""
    checks: list[dict[str, str]] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        parts = raw.split("\t", 2)
        if len(parts) < 2 or not parts[1].strip():
            raise ValueError(f"malformed check line: {raw!r}")
        state = parts[0].strip()
        if state not in CHECK_STATES:
            raise ValueError(f"unknown check state {state!r}")
        checks.append({"name": parts[1].strip(), "state": state, "detail": parts[2].strip() if len(parts) > 2 else ""})
    return checks


def known_secret_values(work_dir: Path | None) -> set[str]:
    """Secret values generated for this run and kept under ``work_dir`` (never written to an artifact)."""
    values: set[str] = set()
    if work_dir is None:
        return values
    users = work_dir / "keycloak-users.env"
    if users.is_file():
        for line in users.read_text().splitlines():
            if "=" in line and any(key in line.split("=", 1)[0] for key in ("PASSWORD", "OTP_SECRET")):
                values.add(line.split("=", 1)[1].strip())
    restore = work_dir / "es-restore-password"
    if restore.is_file():
        values.add(restore.read_text().strip())
    return {v for v in values if len(v) >= MIN_SECRET_LENGTH}


def sanitize_text(text: str, secrets: set[str] | None = None) -> str:
    """Drop workflow commands and redact masked, known and pattern-matched secrets from evidence text."""
    known = {v for v in (secrets or set()) if len(v) >= MIN_SECRET_LENGTH}
    known |= {m for m in ADD_MASK_RE.findall(text) if len(m) >= MIN_SECRET_LENGTH}
    text = WORKFLOW_COMMAND_RE.sub("[workflow command removed]", text)
    for value in sorted(known, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    return SECRET_PAIR_RE.sub(lambda m: m.group(1) + REDACTED, text)


def _masked_values(value: Any) -> set[str]:
    if isinstance(value, str):
        return set(ADD_MASK_RE.findall(value))
    if isinstance(value, list):
        return set().union(*(_masked_values(v) for v in value)) if value else set()
    if isinstance(value, dict):
        return set().union(*(_masked_values(v) for v in value.values())) if value else set()
    return set()


def sanitize_value(value: Any, secrets: set[str] | None = None) -> Any:
    if isinstance(value, str):
        return sanitize_text(value, secrets)
    if isinstance(value, list):
        return [sanitize_value(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: sanitize_value(v, secrets) for k, v in value.items()}
    return value


def _digest(document: dict[str, Any]) -> str:
    body = {key: value for key, value in document.items() if key != "checksum"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def build_phase(
    *,
    phase: str,
    checks: list[dict[str, str]],
    started_at: str,
    finished_at: str,
    target_sha: str,
    run_id: str,
    run_attempt: str,
    details: dict[str, Any] | None = None,
    secrets: set[str] | None = None,
) -> dict[str, Any]:
    # Secrets are collected from the raw check text first so a value printed anywhere in the phase is redacted everywhere.
    secrets = set(secrets or set()) | _masked_values([checks, details or {}])
    checks = sanitize_value(checks, secrets)
    details = sanitize_value(details or {}, secrets)
    if not PHASE_RE.match(phase):
        raise ValueError("invalid phase name")
    if not SHA_RE.match(target_sha):
        raise ValueError("target_sha must be 40 lowercase hex characters")
    if not run_id.isdigit() or not run_attempt.isdigit():
        raise ValueError("run_id and run_attempt must be numeric")
    passed = sum(1 for c in checks if c["state"] == "pass")
    failed = sum(1 for c in checks if c["state"] == "fail")
    skipped = sum(1 for c in checks if c["state"] == "skip")
    status = "pass" if passed > 0 and failed == 0 and skipped == 0 else "fail"
    document: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "phase": phase,
        "status": status,
        "executed_tests": passed + failed,
        "passed_tests": passed,
        "failed_tests": failed,
        "skipped": skipped,
        "checks": checks,
        "started_at": started_at,
        "finished_at": finished_at,
        "target_sha": target_sha,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "details": details or {},
    }
    document["checksum"] = _digest(document)
    return document


def validate_phase(document: Any, *, phase: str | None = None, target_sha: str | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(document, dict):
        return ["phase document must be an object"]
    missing = REQUIRED_KEYS - set(document)
    if missing:
        return [f"missing keys: {', '.join(sorted(missing))}"]
    if document["checksum"] != _digest(document):
        errors.append("checksum mismatch")
    if "::add-mask::" in json.dumps(document) or WORKFLOW_COMMAND_RE.search(json.dumps(document)):
        errors.append("phase document contains a GitHub workflow command (possible secret leak)")
    if phase is not None and document["phase"] != phase:
        errors.append("phase mismatch")
    if target_sha is not None and document["target_sha"] != target_sha:
        errors.append("target_sha mismatch")
    checks = document["checks"]
    if not isinstance(checks, list) or any(
        not isinstance(c, dict) or c.get("state") not in CHECK_STATES for c in checks
    ):
        return [*errors, "invalid checks"]
    states = [c["state"] for c in checks]
    if document["skipped"] != states.count("skip"):
        errors.append("skipped count mismatch")
    if document["executed_tests"] != states.count("pass") + states.count("fail"):
        errors.append("executed count mismatch")
    if document["status"] == "pass" and (document["skipped"] or states.count("fail") or not document["executed_tests"]):
        errors.append("pass status with skipped, failed or zero executed checks")
    return errors


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write")
    write.add_argument("--phase", required=True)
    write.add_argument("--checks", required=True, type=Path, help="TSV: state<TAB>name<TAB>detail")
    write.add_argument("--started-at", required=True)
    write.add_argument("--finished-at", default=None)
    write.add_argument("--target-sha", default=os.environ.get("TARGET_SHA", ""))
    write.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    write.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", ""))
    write.add_argument("--details", type=Path, default=None, help="optional JSON object file")
    write.add_argument("--output", required=True, type=Path)
    check = sub.add_parser("validate")
    check.add_argument("path", type=Path)
    check.add_argument("--phase", default=None)
    check.add_argument("--target-sha", default=None)
    args = parser.parse_args(argv)
    if args.command == "write":
        details = json.loads(args.details.read_text()) if args.details else {}
        document = build_phase(
            phase=args.phase,
            checks=parse_checks(args.checks.read_text()),
            started_at=args.started_at,
            finished_at=args.finished_at or _now(),
            target_sha=args.target_sha,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            details=details,
            secrets=known_secret_values(
                Path(os.environ["PLATFORM_WORK_DIR"]) if "PLATFORM_WORK_DIR" in os.environ else None
            ),
        )
        args.output.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
        print(
            f"phase {document['phase']}: {document['status']} ({document['executed_tests']} executed, {document['skipped']} skipped)"
        )
        return 0 if document["status"] == "pass" else 1
    errors = validate_phase(json.loads(args.path.read_text()), phase=args.phase, target_sha=args.target_sha)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
