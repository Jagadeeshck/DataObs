#!/usr/bin/env python3
"""Independently re-verify a built evidence inventory and emit ``evidence-verification`` evidence.

Runs as a separate job from the builder. For every inventory item it re-fetches the producer run by the
recorded id and checks ``head_sha``, event, attempt and conclusion, re-downloads the recorded artifact,
recomputes the member digest and re-runs the validator. Items that do not reproduce are rewritten as
``failed``. The ``evidence-verification`` item is ``valid`` only if every other item reproduced.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.release.select_producer_evidence import SelectionError, select_artifact
from scripts.security.build_evidence_inventory import (
    PRODUCER,
    SHA,
    VERIFIER,
    Client,
    Context,
    GitHubClient,
    item_checksum,
    load_members,
    load_sources,
    run_validator,
    sha256,
)


def _check_run(item: Mapping[str, Any], spec: Mapping[str, Any], run: Mapping[str, Any], ctx: Context, client: Client):
    if run.get("head_sha") != ctx.sha or item.get("sha") != ctx.sha:
        raise SelectionError("run_head_sha_mismatch")
    if run.get("event") != "workflow_dispatch":
        raise SelectionError("run_event_not_dispatch")
    if int(run.get("run_attempt", 1)) != int(item["attempt"]):
        raise SelectionError("run_attempt_changed")
    if spec["kind"] == "self_artifact":
        if str(run.get("id")) != ctx.run_id or run.get("status") != "in_progress":
            raise SelectionError("self_run_not_qualifying")
        return
    if run.get("status") != "completed":
        raise SelectionError("run_not_completed")
    if spec["kind"] == "job_result":
        if not any(j.get("name") == spec["job"] and j.get("conclusion") == "success" for j in client.jobs(run["id"])):
            raise SelectionError("job_conclusion_not_success")
    elif run.get("conclusion") != "success":
        raise SelectionError("run_conclusion_not_success")


def verify_item(item: Mapping[str, Any], sources: Mapping[str, Any], client: Client, ctx: Context) -> str | None:
    """Return None when the item reproduces, otherwise a stable reason code."""
    try:
        spec = sources[item["evidence_type"]]
        if item.get("checksum") != item_checksum(item):
            return "INVENTORY_ITEM_CHECKSUM_MISMATCH"
        if item.get("environment_class") not in {spec.get("environment_class"), "local"}:
            return "ENVIRONMENT_CLASS_NOT_IN_REGISTRY"
        run = client.run(item["workflow_run_id"])
        _check_run(item, spec, run, ctx, client)
        if item.get("environment_class") == "hosted_static" and (
            item.get("run_event") != run.get("event") or item.get("run_head_sha") != run.get("head_sha")
        ):
            return "RUN_IDENTITY_CHANGED"
        artifact = select_artifact(client.run_artifacts(run["id"]), run["id"], item["source_artifact"])
        if artifact.get("id") != item.get("source_artifact_id"):
            return "ARTIFACT_IDENTITY_CHANGED"
        members, _ = load_members(client, artifact)
        member = members.get(item["source_member"])
        if member is None or sha256(member) != item["source_member_sha256"]:
            return "MEMBER_DIGEST_MISMATCH"
        status, reason = run_validator(spec, members, replace(ctx, run_id=str(run["id"])))
        if status != item["status"] or (reason or None) != item.get("failure_reason"):
            return "VALIDATOR_RESULT_CHANGED"
    except (SelectionError, KeyError, ValueError, OSError) as error:
        return f"REVERIFY_FAILED:{str(error) or type(error).__name__}"
    return None


def verify_inventory(
    inventory: Mapping[str, Any],
    client: Client,
    ctx: Context,
    *,
    workflow: str,
    sources: Mapping[str, Any] | None = None,
    hosted_runner: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    if inventory.get("sha") != ctx.sha or inventory.get("repository") != ctx.repository:
        raise ValueError("inventory target mismatch")
    sources = sources if sources is not None else load_sources()
    now = now or datetime.now(timezone.utc)
    items: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    verified: list[dict[str, str]] = []
    for item in inventory.get("evidence", []):
        reason = verify_item(item, sources, client, ctx)
        out = dict(item)
        if reason is None:
            out["verifier"] = VERIFIER
            verified.append({"evidence_type": item["evidence_type"], "member_sha256": item["source_member_sha256"]})
        else:
            out.update(status="failed", failure_reason=f"VERIFY:{reason}", verifier="")
            failures.append({"evidence_type": str(item.get("evidence_type")), "reason": reason})
        out["checksum"] = item_checksum(out)
        items.append(out)
    if items:
        spec = sources.get("evidence-verification", {})
        record: dict[str, Any] = {
            "evidence_type": "evidence-verification",
            "repository": ctx.repository,
            "sha": ctx.sha,
            "workflow": workflow,
            "workflow_run_id": ctx.run_id,
            "attempt": int(os.getenv("GITHUB_RUN_ATTEMPT", "1")),
            "created_at": now.isoformat(),
            "tool": "verify_evidence_inventory",
            "producer": PRODUCER,
            "verifier": VERIFIER,
            "environment_class": spec.get("environment_class", "hosted") if hosted_runner else "local",
            "status": "failed" if failures else "valid",
            "verified_items": verified,
            "failures": failures,
        }
        if failures:
            record["failure_reason"] = "INVENTORY_ITEMS_NOT_REPRODUCED"
        record["checksum"] = item_checksum(record)
        items.append(record)
    result = {key: value for key, value in inventory.items() if key not in {"evidence"}}
    result["evidence"] = items
    result["verified_by"] = VERIFIER
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not SHA.fullmatch(args.sha):
        parser.error("--sha must be an exact lowercase 40-character commit SHA")
    token = os.getenv("GH_TOKEN")
    if not token:
        parser.error("GH_TOKEN is required")
    ctx = Context(sha=args.sha, repository=args.repository, run_id=str(args.run_id))
    result = verify_inventory(
        json.loads(args.inventory.read_text()),
        GitHubClient(args.repository, token),
        ctx,
        workflow=args.workflow,
        hosted_runner=os.getenv("GITHUB_ACTIONS") == "true",
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    failed = [i["evidence_type"] for i in result["evidence"] if i["status"] == "failed"]
    print(f"verified inventory: items={len(result['evidence'])} failed={failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
