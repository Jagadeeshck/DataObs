#!/usr/bin/env python3
"""Dispatch and boundedly poll the mandatory Beta evidence workflows."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

SHA = re.compile(r"^[0-9a-f]{40}$")


def gh(*args: str, retries: int = 3) -> Mapping[str, Any]:
    """Call GitHub with a small, explicit retry budget (never retry forever)."""
    if not 1 <= retries <= 5:
        raise ValueError("GitHub API retry count must be between 1 and 5")
    for attempt in range(retries):
        result = subprocess.run(["gh", "api", *args], text=True, capture_output=True)
        if result.returncode == 0:
            value = json.loads(result.stdout) if result.stdout.strip() else {}
            if not isinstance(value, dict):
                raise RuntimeError("GitHub API returned a non-object response")
            return value
        if attempt + 1 < retries:
            time.sleep(2**attempt)
    detail = (result.stderr or result.stdout or "").strip()[:500]
    raise RuntimeError(f"GitHub API failed after {retries} attempts: {args[-1]}: {detail}")


def branch_name(ref: str) -> str:
    """Return the bare branch name; the git/ref/heads API path must not repeat refs/heads/."""
    name = ref.removeprefix("refs/heads/")
    if name.startswith("refs/") or not name:
        raise SystemExit("release ref must be a branch")
    return name


def dispatch_args(repository: str, workflow: str, branch: str, workflow_file: Path, target_sha: str) -> list[str]:
    """Build the dispatch call; send target_sha only if the child declares it (else the API returns 422).

    Binding to the exact SHA is kept by verifying the branch head equals target_sha before dispatch and by
    filtering polled runs on head_sha.
    """
    doc = yaml.safe_load(workflow_file.read_text())
    trigger = doc.get(True) or doc.get("on") or {}
    dispatch = trigger.get("workflow_dispatch") if isinstance(trigger, dict) else None
    declared = set((dispatch or {}).get("inputs") or {})
    args = ["--method", "POST", f"repos/{repository}/actions/workflows/{workflow}/dispatches", "-f", f"ref={branch}"]
    if "target_sha" in declared:
        args += ["-f", f"inputs[target_sha]={target_sha}"]
    return args


def existing_producer_runs(repository: str, workflows: list[str], target_sha: str) -> list[str]:
    """Return ``<workflow>#<run id>`` for every successful workflow_dispatch producer run already at ``target_sha``.
    A second dispatch would create duplicate producer runs and make the exact-SHA evidence ambiguous
    (select_producer_evidence requires exactly one), so the non-dry path refuses when any exist.
    """
    found = []
    for workflow in workflows:
        runs = gh(
            f"repos/{repository}/actions/workflows/{workflow}/runs?event=workflow_dispatch&head_sha={target_sha}"
            "&status=success&per_page=100"
        ).get("workflow_runs", [])
        found += [f"{workflow}#{r['id']}" for r in runs if r.get("head_sha") == target_sha]
    return found


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--repository", required=True)
    p.add_argument("--target-sha", required=True)
    p.add_argument("--ref", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--timeout-minutes", type=int, default=90)
    p.add_argument("--poll-seconds", type=int, default=15)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--check-existing-only",
        action="store_true",
        help="exit 1 if qualifying producer runs already exist for the SHA; dispatch nothing, write nothing",
    )
    a = p.parse_args()
    if not SHA.fullmatch(a.target_sha):
        p.error("--target-sha must be an exact lowercase 40-character SHA")
    if not 1 <= a.poll_seconds <= 300 or not 1 <= a.timeout_minutes <= 1440:
        p.error("poll and timeout must be bounded")
    a.ref = branch_name(a.ref)
    manifest = yaml.safe_load(a.manifest.read_text())
    if manifest["repository"] != a.repository:
        p.error("repository does not match manifest")
    workflows = sorted({e["workflow"] for e in manifest["capabilities"] if e["mandatory_for_beta"]})
    if a.check_existing_only or not a.dry_run:
        existing = existing_producer_runs(a.repository, workflows, a.target_sha)
        if existing:
            raise SystemExit(
                "refusing to dispatch: qualifying producer runs already exist for this SHA (a second dispatch would "
                f"make the evidence ambiguous): {', '.join(existing)}"
            )
        if a.check_existing_only:
            return 0
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    report = {
        "schema_version": "1.1",
        "repository": a.repository,
        "target_sha": a.target_sha,
        "ref": a.ref,
        "dispatch_time": started,
        "dry_run": a.dry_run,
        "workflows": [],
        "status": "planned" if a.dry_run else "running",
    }
    if a.dry_run:
        report["workflows"] = [{"workflow": w, "inputs": {"target_sha": a.target_sha}} for w in workflows]
    else:
        branch = gh(f"repos/{a.repository}/git/ref/heads/{a.ref}")
        if branch["object"]["sha"] != a.target_sha:
            raise SystemExit("release ref does not point to target SHA")
        commit = gh(f"repos/{a.repository}/commits/{a.target_sha}")
        compare = gh(f"repos/{a.repository}/compare/{a.target_sha}...main")
        if not commit or compare.get("status") not in {"ahead", "identical"}:
            raise SystemExit("target SHA is not reachable from main")
        dispatch_epoch = time.time()
        for workflow in workflows:
            gh(*dispatch_args(a.repository, workflow, a.ref, Path(".github/workflows") / workflow, a.target_sha))
            report["workflows"].append(
                {
                    "workflow": workflow,
                    "dispatch_time": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "status": "queued",
                }
            )
        deadline = dispatch_epoch + a.timeout_minutes * 60
        pending = {x["workflow"]: x for x in report["workflows"]}
        while pending and time.time() < deadline:
            for workflow, item in list(pending.items()):
                runs = gh(
                    f"repos/{a.repository}/actions/workflows/{workflow}/runs?event=workflow_dispatch&head_sha={a.target_sha}&per_page=20"
                ).get("workflow_runs", [])
                runs = [
                    r
                    for r in runs
                    if dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).timestamp()
                    >= dispatch_epoch - 2
                ]
                if len(runs) > 1:
                    raise SystemExit(f"ambiguous workflow runs for {workflow}")
                if len(runs) == 1:
                    run = runs[0]
                    item.update(
                        {
                            "run_id": run["id"],
                            "run_attempt": run["run_attempt"],
                            "run_url": run["html_url"],
                            "status": run["status"],
                            "conclusion": run["conclusion"],
                        }
                    )
                    if run["status"] == "completed":
                        item["completion_time"] = run.get("updated_at")
                        arts = gh(f"repos/{a.repository}/actions/runs/{run['id']}/artifacts").get("artifacts", [])
                        item["artifacts"] = [{"id": x["id"], "name": x["name"], "expired": x["expired"]} for x in arts]
                        pending.pop(workflow)
            if pending:
                time.sleep(a.poll_seconds)
        report["status"] = (
            "pass" if not pending and all(x.get("conclusion") == "success" for x in report["workflows"]) else "fail"
        )
        if pending:
            report["timeout_workflows"] = sorted(pending)
            for item in pending.values():
                if item.get("run_id"):
                    gh("--method", "POST", f"repos/{a.repository}/actions/runs/{item['run_id']}/cancel")
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return 0 if report["status"] in {"planned", "pass"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
