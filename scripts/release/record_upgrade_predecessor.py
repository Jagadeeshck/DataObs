#!/usr/bin/env python3
"""Record a supported upgrade predecessor from verified hosted upgrade evidence.

Input is a run id. The recorder fetches the run itself from the GitHub API and requires the workflow file
``team-0-upgrade-certification-v1.yml``, event ``workflow_dispatch``, ``head_sha`` equal to the target SHA, conclusion
``success`` and the expected repository (``select_producer_evidence.select_run``). Only then does it download
``upgrade-certification.json`` and ``upgrade-verification.json`` from that run's artifact
``team-0-upgrade-certification-v1-evidence``. Caller-supplied JSON files are never trusted. Nothing is written
unless the evidence is a verified hosted pass bound to the pinned release source and its target SHA is an ancestor of
HEAD. Without ``--write`` the planned diff is printed. This script is the only supported way to set
``supported_predecessor``; hand edits are rejected by ``validate_compatibility_policy.py``.
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import os
import re
import subprocess  # noqa: S404
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.release import select_producer_evidence as producer  # noqa: E402
from scripts.release import upgrade_source  # noqa: E402
from scripts.release import validate_compatibility_policy as policy  # noqa: E402
from scripts.release.local_evidence import local_evidence_reasons  # noqa: E402
from scripts.release.verify_beta_candidate import _get_json  # noqa: E402
from scripts.release.verify_upgrade_certification import KIND, WORKFLOW_FILE, sha256_file  # noqa: E402

POLICY = "docs/release/upgrade-policy.yaml"
MATRIX = "docs/release/compatibility-matrix.yaml"
PLATFORM_MATRIX = "docs/release/supported-platform-matrix.yaml"
PREVIOUS_LINE = "    - {version: null, state: unknown, reason: no_supported_predecessor}"

Ancestor = Callable[[str], bool]


class RecordError(ValueError):
    """The evidence cannot support a predecessor claim."""


def git_ancestor(sha: str, *, root: Path = ROOT, ref: str = "HEAD") -> bool:
    result = subprocess.run(  # noqa: S603,S607
        ["git", "-C", str(root), "merge-base", "--is-ancestor", sha, ref], check=False, capture_output=True
    )
    return result.returncode == 0


def check_evidence(
    evidence: Any, verification: Any, verification_sha256: str, pinned: dict[str, Any], is_ancestor: Ancestor
) -> list[str]:
    """Reasons the evidence cannot be recorded; empty means it can."""
    if not isinstance(evidence, dict) or not isinstance(verification, dict):
        return ["evidence and verification must be JSON objects"]
    reasons = [f"local evidence: {r}" for r in local_evidence_reasons(evidence)]
    target, source = evidence.get("target", {}), evidence.get("source", {})
    workflow = evidence.get("workflow", {})
    if evidence.get("kind") != KIND or evidence.get("status") != "pass" or evidence.get("failure_reasons"):
        reasons.append("evidence is not a passing upgrade-certification")
    if evidence.get("evidence_class") != "hosted" or evidence.get("independently_verified") is not True:
        reasons.append("evidence is not hosted and independently verified")
    if verification.get("status") != "pass" or verification.get("failures"):
        reasons.append("verification did not pass")
    if evidence.get("verification_sha256") != verification_sha256:
        reasons.append("verification file does not match the digest recorded in the evidence")
    if (
        verification.get("exact_sha") != target.get("sha")
        or str(verification.get("workflow_run_id")) != str(workflow.get("run_id"))
        or str(verification.get("workflow_run_attempt")) != str(workflow.get("run_attempt"))
        or str(verification.get("platform_run_id")) != str(target.get("platform_run_id"))
    ):
        reasons.append("verification is bound to a different sha or run than the evidence")
    if workflow.get("file") != WORKFLOW_FILE or workflow.get("event") != "workflow_dispatch":
        reasons.append("evidence was not produced by a dispatch of the upgrade certification workflow")
    if not str(workflow.get("run_id", "")).isdigit() or not str(workflow.get("run_attempt", "")).isdigit():
        reasons.append("workflow run id or attempt missing")
    if (
        source.get("version") != pinned["version"]
        or source.get("source_commit") != pinned["source_commit"]
        or source.get("manifest_asset_sha256") != pinned["release_manifest_asset_sha256"]
        or source.get("chart_digest") != pinned["chart"]["digest"]
        or sorted((i["component"], i["digest"]) for i in source.get("images", []))
        != sorted((i["component"], i["digest"]) for i in pinned["images"])
    ):
        reasons.append("source does not match the pinned release source")
    migrations = evidence.get("migrations", {})
    classification = evidence.get("rollback", {}).get("classification")
    unchanged = migrations.get("unchanged")
    if unchanged is True:
        if migrations.get("terminal_before") != migrations.get("terminal_at_sha"):
            reasons.append("migrations claimed unchanged but the terminal moved")
        if classification in ("application_only_additive_migrations_retained", "blocked_by_migration"):
            reasons.append("additive migrations class recorded although no migration ran")
    elif unchanged is False and migrations.get("additive_forward_only") is True:
        if classification != "blocked_by_migration":
            reasons.append(
                "forward-only upgrade must be classified blocked_by_migration, not an application-only class"
            )
    else:
        reasons.append("migrations are not established as unchanged or additive forward only")
    retention = evidence.get("retention", {})
    if (
        retention.get("object_hash_equal") is not True
        or retention.get("cross_tenant_denied_before_and_after") is not True
    ):
        reasons.append("retention or cross-tenant isolation is not established")
    sha = str(target.get("sha", ""))
    if len(sha) != 40 or not is_ancestor(sha):
        reasons.append("target sha is not an ancestor of HEAD")
    if evidence.get("rollback", {}).get("classification") not in policy.ROLLBACK_CLASSES:
        reasons.append("rollback classification missing")
    return reasons


def evidence_block(evidence: dict[str, Any]) -> dict[str, Any]:
    workflow = evidence["workflow"]
    return {
        "workflow": policy.UPGRADE_WORKFLOW,
        "artifact": policy.UPGRADE_ARTIFACT,
        "run_id": str(workflow["run_id"]),
        "run_attempt": int(workflow["run_attempt"]),
        "sha": evidence["target"]["sha"],
        "source_version": evidence["source"]["version"],
        "target_version": evidence["target"]["version"],
        "source_release_manifest_sha256": evidence["source"]["manifest_asset_sha256"],
        "status": "pass",
    }


def _flow(value: dict[str, Any]) -> str:
    return yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=100000).strip()


def plan_policy(text: str, evidence: dict[str, Any]) -> str:
    """New upgrade-policy.yaml text; only ``current_evidence`` and the one certified path row change."""
    current = yaml.safe_load(text)["current_evidence"]
    pred = evidence["source"]["version"]
    block = evidence_block(evidence)
    recorded = current.get("supported_predecessor")
    if recorded not in (None, pred):
        _require_advance(current, recorded, pred, block["target_version"])
    lines = text.splitlines()
    start = lines.index("current_evidence:")
    end = lines.index("paths:")
    head = [
        "current_evidence:",
        f"  supported_predecessor: '{pred}'",
        f"  status: {policy.CERTIFIED}",
        f"  upgrade_source: '{pred}'",
        f"  rollback_policy: {evidence['rollback']['classification']}",
        "  evidence:",
        *[f"    {k}: {json.dumps(v)}" for k, v in block.items()],
    ]
    target = block["target_version"]
    row = {"source": pred, "target": target, "state": "supported", "evidence": policy.UPGRADE_ARTIFACT}
    kept = [ln for ln in lines[end + 1 :] if not _is_row(ln, pred, target)]
    new = lines[:start] + head + ["paths:", f"  - {_flow(row)}", *kept]
    return "\n".join(new) + "\n"


def _version(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in str(value).split("."))


def _require_advance(current: dict[str, Any], recorded: str, pred: str, target: str) -> None:
    """A newer certified upgrade replaces ``current_evidence`` (older rows stay in ``paths``); never an older or
    unrelated one. Newer means the new source is the recorded target or later, and the new target is later still."""
    recorded_target = str((current.get("evidence") or {}).get("target_version") or "")
    if (
        not recorded_target
        or _version(pred) < _version(recorded_target)
        or _version(target) <= _version(recorded_target)
    ):
        raise RecordError(
            f"a different predecessor {recorded} is already recorded (recorded upgrade {recorded} -> {recorded_target}); "
            f"{pred} -> {target} is not a newer certified upgrade"
        )


def _is_row(line: str, source: str, target: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("- {"):
        return False
    row = yaml.safe_load(stripped[2:])
    return isinstance(row, dict) and row.get("source") == source and row.get("target") == target


def plan_matrix(text: str, evidence: dict[str, Any]) -> str:
    pred = evidence["source"]["version"]
    new_line = f"    - {_flow({'version': pred, 'state': 'supported', 'evidence': policy.UPGRADE_ARTIFACT})}"
    if text.count(PREVIOUS_LINE) == 1:
        return text.replace(PREVIOUS_LINE, new_line)
    lines = text.splitlines()
    header = "  previous_dataobs:"
    if header not in lines:
        raise RecordError("compatibility-matrix.yaml has no previous_dataobs list")
    at = lines.index(header) + 1
    if lines[at] == new_line:
        return text
    entries = []
    for line in lines[at:]:
        if not line.startswith("    - {"):
            break
        entries.append(yaml.safe_load(line.strip()[2:]))
    supported = [e for e in entries if e.get("state") == "supported" and e.get("evidence") == policy.UPGRADE_ARTIFACT]
    if (
        supported
        and len(supported) == len(entries)
        and all(_version(e["version"]) < _version(pred) for e in supported)
        and new_line not in lines
    ):
        # Newest predecessor first: the validator reads the first entry as the current predecessor.
        return "\n".join([*lines[:at], new_line, *lines[at:]]) + "\n"
    raise RecordError("compatibility-matrix.yaml previous_dataobs is neither the pre-evidence line nor this claim")


def plan_platform_matrix(text: str, evidence: dict[str, Any]) -> str:
    """Only a profile for the target version that already records a release is updated; otherwise unchanged."""
    target = evidence["target"]["version"]
    profiles = yaml.safe_load(text).get("supported", [])
    match = [p for p in profiles if str(p.get("dataobs_version")) == target and p.get("release")]
    if not match:
        return text
    lines = text.splitlines()
    out, inside = [], False
    for line in lines:
        if line.startswith("  - profile:"):
            inside = False
        if line.strip().startswith("dataobs_version:") and line.split(":", 1)[1].strip().strip("\"'") == target:
            inside = True
        if inside and line.startswith("    upgrade_source:"):
            line = f"    upgrade_source: \"{evidence['source']['version']}\""
        if inside and line.startswith("    rollback_policy:"):
            line = f"    rollback_policy: {evidence['rollback']['classification']}"
        out.append(line)
    return "\n".join(out) + "\n"


def plan(root: Path, evidence: dict[str, Any]) -> dict[str, tuple[str, str]]:
    changes = {}
    for name, fn in ((POLICY, plan_policy), (MATRIX, plan_matrix), (PLATFORM_MATRIX, plan_platform_matrix)):
        old = (root / name).read_text()
        new = fn(old, evidence)
        if new != old:
            changes[name] = (old, new)
    return changes


EVIDENCE_FILE = "upgrade-certification.json"
VERIFICATION_FILE = "upgrade-verification.json"
SHA = re.compile(r"^[0-9a-f]{40}$")
GetRun = Callable[[str], dict[str, Any]]
Fetch = Callable[[dict[str, Any]], bytes]


def fetch_run_evidence(
    run_id: str,
    *,
    repository: str,
    target_sha: str,
    get_run: GetRun,
    list_artifacts: Callable[[str], list[Any]],
    fetch: Fetch,
    dest: Path,
) -> tuple[Path, Path]:
    """Select the run via ``select_run`` and write its two artifact files into ``dest``; fail closed."""
    if not SHA.fullmatch(target_sha):
        raise RecordError("target sha must be an exact lowercase 40-character commit SHA")
    if not str(run_id).isdigit():
        raise RecordError("run id must be numeric")
    try:
        run = producer.select_run(
            [get_run(run_id)], repository=repository, workflow_file=WORKFLOW_FILE, target_sha=target_sha
        )
        if str(run.get("id")) != str(run_id):
            raise RecordError("fetched run does not match the requested run id")
        artifact = producer.select_artifact(list_artifacts(run_id), run.get("id"), policy.UPGRADE_ARTIFACT)
        members = producer._safe_members(zipfile.ZipFile(io.BytesIO(fetch(dict(artifact)))))
    except producer.SelectionError as error:
        raise RecordError(f"run not accepted: {error}") from error
    except zipfile.BadZipFile as error:
        raise RecordError("run not accepted: invalid_archive") from error
    if EVIDENCE_FILE not in members or VERIFICATION_FILE not in members:
        raise RecordError("run artifact does not hold both the evidence and the verification file")
    paths = (dest / EVIDENCE_FILE, dest / VERIFICATION_FILE)
    paths[0].write_bytes(members[EVIDENCE_FILE])
    paths[1].write_bytes(members[VERIFICATION_FILE])
    return paths


def record(
    root: Path,
    evidence_path: Path,
    verification_path: Path,
    *,
    is_ancestor: Ancestor | None = None,
    write: bool = False,
    run_id: str | None = None,
    target_sha: str | None = None,
) -> dict[str, tuple[str, str]]:
    evidence = json.loads(evidence_path.read_text())
    verification = json.loads(verification_path.read_text())
    if run_id is not None and str(evidence.get("workflow", {}).get("run_id")) != str(run_id):
        raise RecordError("evidence run id differs from the fetched run")
    if target_sha is not None and evidence.get("target", {}).get("sha") != target_sha:
        raise RecordError("evidence target sha differs from the fetched run")
    pinned_path = root / f"docs/release/upgrade-sources/v{evidence.get('source', {}).get('version')}.json"
    try:
        pinned = upgrade_source.load(pinned_path)
    except (upgrade_source.SourceError, OSError) as error:
        raise RecordError(f"no pinned release source for the evidence: {error}") from error
    ancestor = is_ancestor or (lambda sha: git_ancestor(sha, root=root))
    reasons = check_evidence(evidence, verification, sha256_file(verification_path), pinned, ancestor)
    if reasons:
        raise RecordError("; ".join(reasons))
    changes = plan(root, evidence)
    if write:
        for name, (_, new) in changes.items():
            (root / name).write_text(new)
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    token = os.getenv("GH_TOKEN")
    if not token:
        parser.error("GH_TOKEN is required")
    base = f"https://api.github.com/repos/{args.repository}"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            epath, vpath = fetch_run_evidence(
                args.run_id,
                repository=args.repository,
                target_sha=args.target_sha,
                get_run=lambda rid: _get_json(f"{base}/actions/runs/{rid}", token),
                list_artifacts=lambda rid: _get_json(f"{base}/actions/runs/{rid}/artifacts?per_page=100", token).get(
                    "artifacts", []
                ),
                fetch=lambda art: producer._download(art["archive_download_url"], token),
                dest=Path(tmp),
            )
            changes = record(args.root, epath, vpath, write=args.write, run_id=args.run_id, target_sha=args.target_sha)
    except (RecordError, OSError, ValueError, KeyError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 1
    for name, (old, new) in changes.items():
        sys.stdout.writelines(
            difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}")
        )
    if not changes:
        print("no change: the claim is already recorded")
    elif not args.write:
        print("\n(dry run: pass --write to apply)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
