#!/usr/bin/env python3
"""Validate the compatibility matrix, upgrade policy and deprecations.

A supported predecessor can only be claimed with hosted upgrade evidence: ``record_upgrade_predecessor.py`` writes the
claim from a verified ``upgrade-certification.json`` and this validator rejects any claim whose evidence block is absent,
from another workflow, or not bound to the pinned release source (``docs/release/upgrade-sources/``).
"""

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.release import upgrade_source  # noqa: E402

UPGRADE_WORKFLOW = "team-0-upgrade-certification-v1.yml"
UPGRADE_ARTIFACT = "team-0-upgrade-certification-v1-evidence"
CERTIFIED = "supported_predecessor_certified"
NO_PREDECESSOR = "no_supported_predecessor"
ROLLBACK_CLASSES = {
    "application_only_no_migration_change",
    "blocked_by_migration",
    "unvalidated",
}
EVIDENCE_KEYS = {
    "workflow",
    "artifact",
    "run_id",
    "run_attempt",
    "sha",
    "source_version",
    "target_version",
    "source_release_manifest_sha256",
    "status",
}
SHA = re.compile(r"^[0-9a-f]{40}$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
NO_EVIDENCE = "predecessor claim without hosted upgrade evidence"
NOT_PINNED = "predecessor claim does not match pinned source"


def predecessor_errors(upgrade: dict[str, Any], matrix: dict[str, Any], root: Path = ROOT) -> list[str]:
    current = upgrade.get("current_evidence", {})
    predecessor = current.get("supported_predecessor")
    previous = (matrix.get("dimensions", {}).get("previous_dataobs") or [{}])[0]
    if predecessor is None:
        errors = []
        if current.get("status") != NO_PREDECESSOR or current.get("upgrade_source") is not None:
            errors.append("no predecessor claimed: status must be no_supported_predecessor and upgrade_source null")
        if previous.get("version") is not None:
            errors.append("compatibility matrix names a predecessor the upgrade policy does not support")
        return errors
    evidence = current.get("evidence")
    if not isinstance(evidence, dict) or set(evidence) != EVIDENCE_KEYS:
        return [NO_EVIDENCE]
    errors = []
    if (
        evidence["workflow"] != UPGRADE_WORKFLOW
        or evidence["artifact"] != UPGRADE_ARTIFACT
        or evidence["status"] != "pass"
    ):
        errors.append(NO_EVIDENCE)
    ids_ok = str(evidence["run_id"]).isdigit() and str(evidence["run_attempt"]).isdigit()
    if not ids_ok or not SHA.match(str(evidence["sha"])):
        errors.append(NO_EVIDENCE)
    if not VERSION.match(str(predecessor)) or not VERSION.match(str(evidence["target_version"])):
        errors.append(NO_EVIDENCE)
    pinned_path = root / f"docs/release/upgrade-sources/v{predecessor}.json"
    try:
        pinned = upgrade_source.load(pinned_path)
    except (upgrade_source.SourceError, OSError):
        return [*errors, NOT_PINNED]
    if (
        evidence["source_version"] != predecessor
        or pinned["version"] != predecessor
        or evidence["source_release_manifest_sha256"] != pinned["release_manifest_asset_sha256"]
        or not SHA256.match(str(evidence["source_release_manifest_sha256"]))
    ):
        errors.append(NOT_PINNED)
    if current.get("status") != CERTIFIED:
        errors.append("predecessor claimed but status is not supported_predecessor_certified")
    if current.get("upgrade_source") != predecessor:
        errors.append("upgrade_source must equal the supported predecessor")
    if current.get("rollback_policy") not in ROLLBACK_CLASSES:
        errors.append("rollback_policy must be a classification recorded by the upgrade evidence")
    if (
        previous.get("version") != predecessor
        or previous.get("state") != "supported"
        or previous.get("evidence") != UPGRADE_ARTIFACT
    ):
        errors.append("compatibility matrix previous_dataobs does not reference the predecessor evidence")
    rows = [
        p
        for p in upgrade.get("paths", [])
        if p.get("source") == predecessor and p.get("target") == evidence["target_version"]
    ]
    if len(rows) != 1 or rows[0].get("state") != "supported":
        errors.append("upgrade policy has no single supported path for the certified pair")
    # Earlier certified predecessors stay listed after the newest one; each needs its own supported path and pin.
    for earlier in (matrix.get("dimensions", {}).get("previous_dataobs") or [])[1:]:
        version = earlier.get("version")
        if earlier.get("state") != "supported" or earlier.get("evidence") != UPGRADE_ARTIFACT:
            errors.append("compatibility matrix lists an earlier predecessor without the upgrade evidence")
            continue
        has_path = any(p.get("source") == version and p.get("state") == "supported" for p in upgrade.get("paths", []))
        if not has_path or not (root / f"docs/release/upgrade-sources/v{version}.json").is_file():
            errors.append(f"earlier predecessor {version} has no supported path or pinned source")
    return errors


def forward_only_errors(upgrade: dict[str, Any]) -> list[str]:
    """A forward-only path (additive migrations) must say rollback is blocked by the migrations."""
    errors = []
    for path in upgrade.get("forward_only_paths", []) or []:
        label = f"forward-only path {path.get('source')} -> {path.get('target')}"
        if path.get("rollback_class") != "blocked_by_migration":
            errors.append(f"{label}: rollback_class must be blocked_by_migration, not an application-only class")
        if not path.get("migrations_added") or not path.get("manual_recovery"):
            errors.append(f"{label}: migrations_added and manual_recovery are required")
    return errors


def validate(matrix: dict[str, Any], upgrade: dict[str, Any], deps: dict[str, Any], root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    for dimension, entries in matrix.get("dimensions", {}).items():
        for entry in entries:
            if entry.get("state") not in {"supported", "compatible_but_unvalidated", "incompatible", "unknown"}:
                errors.append(f"{dimension}: invalid state")
    for item in deps.get("deprecations", []):
        if item["status"] not in {"planned", "active", "removed", "withdrawn"}:
            errors.append(f"{item['id']}: invalid status")
        if item.get("removal_version") and item["removal_version"] < item["deprecated_version"]:
            errors.append(f"{item['id']}: invalid version ordering")
    errors += predecessor_errors(upgrade, matrix, root)
    errors += forward_only_errors(upgrade)
    return errors


def main():
    matrix = yaml.safe_load((ROOT / "docs/release/compatibility-matrix.yaml").read_text())
    upgrade = yaml.safe_load((ROOT / "docs/release/upgrade-policy.yaml").read_text())
    deps = yaml.safe_load((ROOT / "docs/release/deprecations.yaml").read_text())
    errors = validate(matrix, upgrade, deps)
    print(json.dumps({"state": "invalid" if errors else "valid", "errors": errors}, indent=2))
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
