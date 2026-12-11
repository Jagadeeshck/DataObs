#!/usr/bin/env python3
"""Fail-closed verification for a Team 0 evidence artifact."""

import argparse
import hashlib
import json
import re
from pathlib import Path

REQUIRED_REPORTS = (
    "route-security-report.json",
    "secret-handling-report.json",
    "audit-safety-report.json",
    "workflow-security-report.json",
    "security-posture-report.json",
    "security-release-gate.json",
    "evidence-inventory.json",
)


def verify(
    directory: Path, sha: str, repository: str, workflow_run_id: str | None = None, event: str | None = None
) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("target SHA must be exact")
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("exact_sha") != sha or manifest.get("repository") != repository:
        raise ValueError("manifest target mismatch")
    required_provenance = {"workflow", "workflow_run_id", "run_attempt", "event", "generated_at"}
    if not required_provenance <= manifest.keys():
        raise ValueError("manifest provenance is incomplete")
    if workflow_run_id is not None and str(manifest.get("workflow_run_id")) != str(workflow_run_id):
        raise ValueError("manifest workflow run id mismatch")
    if event is not None and manifest.get("event") != event:
        raise ValueError("manifest event mismatch")
    if manifest.get("independently_verified") is not False:
        raise ValueError("integrity verification is not independent verification")
    entries = {item["path"]: item["sha256"] for item in manifest.get("files", [])}
    if set(entries) != set(REQUIRED_REPORTS):
        raise ValueError("manifest inventory does not contain exactly the required reports")
    for name in REQUIRED_REPORTS:
        path = directory / name
        if not path.is_file():
            raise FileNotFoundError(name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != entries[name]:
            raise ValueError(f"checksum mismatch: {name}")
        report = json.loads(path.read_text())
        if (report.get("sha") or report.get("exact_sha")) != sha:
            raise ValueError(f"mixed producer SHA: {name}")
    posture = json.loads((directory / "security-posture-report.json").read_text())
    gate = json.loads((directory / "security-release-gate.json").read_text())
    if gate.get("state") != posture.get("overall_state"):
        raise ValueError("gate state does not match posture overall_state")
    if gate.get("release_authorized") is not (gate.get("state") == "PASS"):
        raise ValueError("gate release_authorized is inconsistent with its state")
    if posture.get("repository") != repository or gate.get("repository") != repository:
        raise ValueError("posture/gate repository mismatch")
    if workflow_run_id is not None and str(gate.get("workflow_run_id")) != str(workflow_run_id):
        raise ValueError("gate workflow run id mismatch")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repository", default="Jagadeeshck/DataObs")
    parser.add_argument("--workflow-run-id")
    parser.add_argument("--event")
    args = parser.parse_args()
    verify(args.directory, args.sha, args.repository, args.workflow_run_id, args.event)


if __name__ == "__main__":
    main()
