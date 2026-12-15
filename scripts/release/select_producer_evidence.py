#!/usr/bin/env python3
"""Select exact-SHA security and supported-platform producer evidence for release authorization.

Fail closed: every item must come from exactly one successful ``workflow_dispatch`` run whose
``head_sha`` equals the target SHA, from exactly one unexpired artifact of that run, and must pass
integrity checks. States are returned verbatim (an INCOMPLETE security gate is never upgraded).
Committed files (for example the repository ``evidence/`` tree) are never read.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.release.local_evidence import MARKER_FILE, local_evidence_reasons
from scripts.release.verify_beta_candidate import _get_json, github_request
from scripts.security.evaluate_security_posture import evaluate as evaluate_posture
from scripts.security.evaluate_security_posture import load as load_yaml
from scripts.security.verify_security_evidence import REQUIRED_REPORTS
from scripts.security.verify_security_evidence import verify as verify_security_bundle

SHA = re.compile(r"^[0-9a-f]{40}$")
SECURITY_WORKFLOW = "team-0-security-compliance-evidence-v1.yml"
SECURITY_ARTIFACT = "team-0-security-compliance-evidence-v1-evidence"
PLATFORM_WORKFLOW = "team-0-first-supported-platform-release-v1.yml"
PLATFORM_ARTIFACT = "team-0-first-supported-platform-release-v1-evidence"
PLATFORM_FILE = "supported-platform.json"
MAX_MEMBER = 25_000_000
MAX_ARCHIVE = 50_000_000
ROOT = Path(__file__).resolve().parents[2]
CONTROL_KEYS = ("state", "effective_state", "evidence_state", "blocker")


class SelectionError(ValueError):
    """Raised with a stable reason code when producer evidence cannot be selected."""


def select_run(
    runs: Sequence[Mapping[str, Any]],
    *,
    repository: str,
    workflow_file: str,
    target_sha: str,
    events: Sequence[str] = ("workflow_dispatch",),
) -> Mapping[str, Any]:
    candidates = [
        run
        for run in runs
        if run.get("head_sha") == target_sha
        and run.get("status") == "completed"
        and run.get("event") in events
        and str(run.get("path", "")).endswith(workflow_file)
        and run.get("repository", {}).get("full_name") == repository
    ]
    if not candidates:
        raise SelectionError("missing_qualifying_run")
    latest: dict[Any, Mapping[str, Any]] = {}
    for item in candidates:
        key = item.get("id")
        if int(item.get("run_attempt", 1)) >= int(latest.get(key, {}).get("run_attempt", 0)):
            latest[key] = item
    successful = [item for item in latest.values() if item.get("conclusion") == "success"]
    if len(successful) > 1:
        raise SelectionError("ambiguous_successful_runs")
    if not successful:
        raise SelectionError("run_conclusion_not_success")
    return successful[0]


def select_artifact(artifacts: Sequence[Mapping[str, Any]], run_id: Any, name: str) -> Mapping[str, Any]:
    matching = [
        item
        for item in artifacts
        if item.get("workflow_run", {}).get("id") == run_id
        and item.get("name") == name
        and not item.get("expired", False)
    ]
    if len(matching) != 1:
        raise SelectionError("artifact_missing_or_ambiguous")
    return matching[0]


def _safe_members(archive: zipfile.ZipFile) -> dict[str, bytes]:
    members: dict[str, bytes] = {}
    for info in archive.infolist():
        path = Path(info.filename)
        if info.is_dir():
            continue
        if path.is_absolute() or ".." in path.parts or info.file_size > MAX_MEMBER:
            raise SelectionError("unsafe_archive_member")
        if path.name in members:
            raise SelectionError("duplicate_archive_member")
        members[path.name] = archive.read(info)
    return members


def _reevaluate(inventory: Mapping[str, Any], posture: Mapping[str, Any]) -> dict[str, Any]:
    try:
        now = datetime.fromisoformat(str(posture["generated_at"]))
    except (KeyError, ValueError) as error:
        raise SelectionError("security_posture_generated_at_invalid") from error
    evidence = inventory.get("evidence")
    if not isinstance(evidence, list):
        raise SelectionError("security_inventory_invalid")
    return evaluate_posture(
        load_yaml(ROOT / "docs/security/security-controls.yaml"),
        load_yaml(ROOT / "docs/security/security-evidence-registry.yaml"),
        evidence,
        str(posture.get("sha")),
        str(posture.get("profile")),
        now=now,
    )


def _posture_matches(posture: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    if posture.get("overall_state") != expected["overall_state"]:
        return False
    rows = {r.get("control_id"): r for r in posture.get("controls", [])}
    if set(rows) != {r["control_id"] for r in expected["controls"]}:
        return False
    return all(all(rows[r["control_id"]].get(k) == r[k] for k in CONTROL_KEYS) for r in expected["controls"])


def load_security(zip_bytes: bytes, *, target_sha: str, repository: str, run: Mapping[str, Any]) -> dict[str, Any]:
    """Return {'posture': ..., 'gate': ...} verbatim after verifying the producer bundle."""
    try:
        members = _safe_members(zipfile.ZipFile(io.BytesIO(zip_bytes)))
    except zipfile.BadZipFile as error:
        raise SelectionError("invalid_archive") from error
    expected = set(REQUIRED_REPORTS) | {"manifest.json"}
    if set(members) != expected:
        raise SelectionError("security_bundle_inventory_mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in members.items():
            (Path(tmp) / name).write_bytes(data)
        try:
            verify_security_bundle(
                Path(tmp), target_sha, repository, workflow_run_id=str(run["id"]), event="workflow_dispatch"
            )
        except (ValueError, KeyError, OSError) as error:
            raise SelectionError(f"security_bundle_invalid: {error}") from error
    posture = json.loads(members["security-posture-report.json"])
    gate = json.loads(members["security-release-gate.json"])
    if posture.get("sha") != target_sha or gate.get("sha") != target_sha:
        raise SelectionError("security_sha_mismatch")
    if posture.get("profile") != "production":
        raise SelectionError("security_profile_not_production")
    if posture.get("validation_errors") != []:
        raise SelectionError("security_posture_validation_errors")
    try:
        expected = _reevaluate(json.loads(members["evidence-inventory.json"]), posture)
    except (json.JSONDecodeError, AttributeError, TypeError, KeyError) as error:
        raise SelectionError("security_inventory_invalid") from error
    if not _posture_matches(posture, expected):
        raise SelectionError("security_posture_inventory_mismatch")
    return {"posture": posture, "gate": gate}


def _reject_local_members(members: Mapping[str, bytes]) -> None:
    """Local-Docker runs are never evidence: refuse the marker file or any marked/local-registry JSON member."""
    if MARKER_FILE in members:
        raise SelectionError("platform_local_non_evidence")
    for name, data in members.items():
        if not name.endswith(".json"):
            continue
        try:
            document = json.loads(data)
        except ValueError:
            continue
        if local_evidence_reasons(document):
            raise SelectionError("platform_local_non_evidence")


def load_platform(zip_bytes: bytes, *, target_sha: str, run: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the supported-platform artifact contract; data comes only from the downloaded archive."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
        members = _safe_members(archive)
    except zipfile.BadZipFile as error:
        raise SelectionError("invalid_archive") from error
    if PLATFORM_FILE not in members:
        raise SelectionError("platform_file_missing")
    _reject_local_members(members)
    doc = json.loads(members[PLATFORM_FILE])
    if not isinstance(doc, dict):
        raise SelectionError("platform_not_object")
    checks = {
        "platform_schema": doc.get("schema_version") == "1.0",
        "platform_sha_mismatch": doc.get("exact_sha") == target_sha,
        "platform_run_id_mismatch": str(doc.get("workflow_run_id")) == str(run["id"]),
        "platform_status_not_pass": doc.get("status") == "pass",
        "platform_not_hosted_evidence": doc.get("evidence_class") == "hosted",
        "platform_name_empty": isinstance(doc.get("platform"), str) and bool(doc["platform"].strip()),
        "platform_kubernetes_version_empty": isinstance(doc.get("kubernetes_version"), str)
        and bool(doc["kubernetes_version"].strip()),
        "platform_not_independently_verified": doc.get("independently_verified") is True,
    }
    for code, ok in checks.items():
        if not ok:
            raise SelectionError(code)
    checksums = doc.get("checksums")
    if not isinstance(checksums, dict) or not checksums:
        raise SelectionError("platform_checksums_missing")
    for name, digest in checksums.items():
        data = members.get(Path(str(name)).name)
        if Path(str(name)).name == PLATFORM_FILE or data is None or hashlib.sha256(data).hexdigest() != digest:
            raise SelectionError("platform_checksum_mismatch")
    return doc


def _download(url: str, token: str) -> bytes:
    with urllib.request.urlopen(github_request(url, token), timeout=60) as response:  # noqa: S310
        payload = response.read(MAX_ARCHIVE + 1)
    if len(payload) > MAX_ARCHIVE:
        raise SelectionError("archive_too_large")
    return payload


def _list(base: str, workflow: str, artifact: str, sha: str, token: str) -> tuple[list[Any], list[Any]]:
    wf = urllib.parse.quote(workflow, safe="")
    runs = _get_json(f"{base}/actions/workflows/{wf}/runs?head_sha={sha}&per_page=100", token).get("workflow_runs", [])
    arts = _get_json(f"{base}/actions/artifacts?name={urllib.parse.quote(artifact)}&per_page=100", token).get(
        "artifacts", []
    )
    return list(runs), list(arts)


def _write_new(path: Path, value: Mapping[str, Any]) -> None:
    # 'x' refuses to overwrite: a stale file already in the output directory must fail, not win.
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(value, indent=2, sort_keys=True) + "\n")


def select(
    which: str,
    *,
    repository: str,
    target_sha: str,
    runs_for: Callable[[str, str], tuple[list[Any], list[Any]]],
    fetch: Callable[[Mapping[str, Any]], bytes],
) -> dict[str, dict[str, Any]]:
    """Return {filename: document} for the requested producers; raises SelectionError on first failure."""
    out: dict[str, dict[str, Any]] = {}
    if which in ("all", "security"):
        runs, arts = runs_for(SECURITY_WORKFLOW, SECURITY_ARTIFACT)
        run = select_run(runs, repository=repository, workflow_file=SECURITY_WORKFLOW, target_sha=target_sha)
        art = select_artifact(arts, run.get("id"), SECURITY_ARTIFACT)
        loaded = load_security(fetch(art), target_sha=target_sha, repository=repository, run=run)
        out["security-posture-report.json"] = loaded["posture"]
        out["security-release-gate.json"] = loaded["gate"]
    if which in ("all", "platform"):
        runs, arts = runs_for(PLATFORM_WORKFLOW, PLATFORM_ARTIFACT)
        run = select_run(runs, repository=repository, workflow_file=PLATFORM_WORKFLOW, target_sha=target_sha)
        art = select_artifact(arts, run.get("id"), PLATFORM_ARTIFACT)
        out[PLATFORM_FILE] = load_platform(fetch(art), target_sha=target_sha, run=run)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--only", choices=["security", "platform"])
    args = parser.parse_args()
    if not SHA.fullmatch(args.target_sha):
        parser.error("--target-sha must be an exact lowercase 40-character commit SHA")
    token = os.getenv("GH_TOKEN")
    if not token:
        parser.error("GH_TOKEN is required")
    base = f"https://api.github.com/repos/{args.repository}"
    which = args.only or "all"
    failures: list[str] = []
    for item in ("security", "platform") if which == "all" else (which,):
        try:
            documents = select(
                item,
                repository=args.repository,
                target_sha=args.target_sha,
                runs_for=lambda workflow, artifact: _list(base, workflow, artifact, args.target_sha, token),
                fetch=lambda artifact: _download(artifact["archive_download_url"], token),
            )
            args.output_dir.mkdir(parents=True, exist_ok=True)
            stale = [name for name in documents if (args.output_dir / name).exists()]
            if stale:
                raise FileExistsError("refusing to overwrite pre-existing evidence: " + ", ".join(stale))
            for name, document in documents.items():
                _write_new(args.output_dir / name, document)
        except (SelectionError, FileExistsError, json.JSONDecodeError, OSError, KeyError) as error:
            failures.append(f"{item}: {type(error).__name__}: {error}")
    for failure in failures:
        print(f"::error::producer evidence not selected: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
