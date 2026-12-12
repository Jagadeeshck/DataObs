#!/usr/bin/env python3
"""Report which workflows the local CI runner can execute as written.

Usage: scripts/ci/local_ci_coverage.py [--json]
Every .github/workflows/*.yml is exactly one of:
  runnable    every job key, step key, action, shell, expression and called workflow is modelled by local_ci.py
  hosted-only publishes, signs, releases or needs repository secrets (local_ci.HOSTED_ONLY_WORKFLOWS); never run locally
  blocked     something is not modelled (should be none)
Exit 1 only when a workflow is blocked.
"""

import argparse
import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_ci", ROOT / "scripts/ci/local_ci.py")
local_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_ci)

CTX = {"github": {}, "inputs": {}, "steps": {}, "needs": {}, "env": {}, "runner": {}, "job": {}, "matrix": {}}
WORKFLOWS = ROOT / ".github/workflows"


def _call_blockers(job_id: str, job: dict, seen: tuple[str, ...]) -> list[str]:
    uses = str(job["uses"])
    found = []
    extra = set(job) - local_ci.CALL_JOB_KEYS
    if extra:
        found.append(f"{job_id}: reusable workflow call keys {sorted(extra)}")
    match = re.fullmatch(r"\./\.github/workflows/([A-Za-z0-9_.-]+\.ya?ml)", uses)
    callee_path = WORKFLOWS / match.group(1) if match else None
    if not callee_path or not callee_path.is_file():
        return found + [f"{job_id}: reusable workflow {uses} is not a local file"]
    if callee_path.name in local_ci.HOSTED_ONLY_WORKFLOWS or callee_path.name in seen:
        return found + [f"{job_id}: reusable workflow {uses} is hosted-only or recursive"]
    callee = yaml.safe_load(callee_path.read_text())
    on = local_ci.workflow_on(callee)
    call = (on.get("workflow_call") if isinstance(on, dict) else None) or {}
    if not isinstance(on, dict) or "workflow_call" not in on:
        found.append(f"{job_id}: {uses} has no on.workflow_call")
    if call.get("outputs"):
        found.append(f"{job_id}: {uses} declares workflow_call outputs")
    unknown = set(job.get("with") or {}) - set(call.get("inputs") or {})
    if unknown:
        found.append(f"{job_id}: with keys {sorted(unknown)} not declared by {uses}")
    secrets = job.get("secrets")
    if secrets not in (None, "inherit") and not isinstance(secrets, dict):
        found.append(f"{job_id}: secrets must be inherit or a mapping")
    found += [f"{job_id} -> {item}" for item in workflow_blockers(callee, seen + (callee_path.name,))]
    return found


def workflow_blockers(
    wf: dict,
    seen: tuple[str, ...] = (),
    skip_jobs: frozenset = frozenset(),
    secrets_ok: bool = False,
    local_platform_mode: bool = False,
) -> list[str]:
    """Blockers for a plain run. ``local_platform_mode`` models ``--local-platform``: the actions in
    ``local_platform.LOCAL_ACTIONS`` are substituted and environment secrets are replaced by local stand-ins."""
    found = []
    ctx = {**CTX, "secrets": {}} if secrets_ok or local_platform_mode else CTX
    for job_id, job in (wf.get("jobs") or {}).items():
        if job_id in skip_jobs:
            continue
        if "uses" in job:
            found += _call_blockers(job_id, job, seen)
            continue
        extra = set(job) - local_ci.JOB_KEYS
        if extra:
            found.append(f"{job_id}: job keys {sorted(extra)}")
        if "strategy" in job:
            extra = set(job["strategy"]) - local_ci.STRATEGY_KEYS
            if extra:
                found.append(f"{job_id}: strategy keys {sorted(extra)}")
            if job.get("outputs"):
                found.append(f"{job_id}: outputs on a matrix job")
        if "environment" in job and local_ci.secret_references(job) and not local_platform_mode:
            found.append(f"{job_id}: environment job reads secrets")
        for step in job.get("steps", []) or []:
            extra = set(step) - local_ci.STEP_KEYS
            if extra:
                found.append(f"{job_id}: step keys {sorted(extra)}")
            uses = step.get("uses", "").split("@")[0]
            if local_platform_mode and uses in local_ci.local_platform.LOCAL_ACTIONS:
                pass  # substituted by --local-platform; plain runs still refuse it (HOSTED_ONLY_ACTIONS)
            elif uses in local_ci.HOSTED_ONLY_ACTIONS:
                found.append(f"{job_id}: hosted-only action {uses} in a workflow not classified hosted-only")
            elif uses and uses not in local_ci.MODELLED_ACTIONS:
                found.append(f"{job_id}: action {uses}")
            version = str((step.get("with") or {}).get("python-version", ""))
            if uses == "actions/setup-python" and version and "${{" not in version:
                if version not in local_ci.PYTHON_VERSIONS:
                    found.append(f"{job_id}: python-version {version} not in runner image")
            if step.get("shell") not in (None, "bash"):
                found.append(f"{job_id}: shell {step['shell']}")
        for expr in (e for value in local_ci._strings(job) for e in re.findall(r"\$\{\{(.*?)\}\}", value, flags=re.S)):
            try:
                local_ci.Expr(expr, ctx, {"failed": False}).evaluate()
            except local_ci.Unsupported as error:
                found.append(f"{job_id}: expression {str(error)[:80]}")
    return sorted(set(found))


def blockers(path: Path) -> list[str]:
    return workflow_blockers(yaml.safe_load(path.read_text()), (path.name,))


def classify() -> dict:
    runnable, hosted_only, blocked, partial, needs_secret_flag = [], {}, {}, {}, []
    local_platform_only: dict[str, str] = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        if path.name in local_ci.HOSTED_ONLY_WORKFLOWS:
            hosted_only[path.name] = local_ci.HOSTED_ONLY_WORKFLOWS[path.name]
            continue
        wf = yaml.safe_load(path.read_text())
        if path.name == local_ci.local_platform.WORKFLOW_NAME:
            # Refused by a plain run (hosted-only actions, secrets); modelled only by --local-platform. Every
            # remaining blocker under that mode still lands in "blocked".
            items = workflow_blockers(wf, (path.name,), local_platform_mode=True)
            if items:
                blocked[path.name] = items
            else:
                local_platform_only[path.name] = (
                    "runs only with --local-platform (local non-evidence stand-ins for registry login, image build "
                    "and cosign); a plain run refuses its hosted-only actions"
                )
            continue
        skip = frozenset(local_ci.HOSTED_ONLY_JOBS.get(path.name, {}))
        if skip:
            partial[path.name] = local_ci.HOSTED_ONLY_JOBS[path.name]
        items = workflow_blockers(wf, (path.name,), skip)
        if items and not workflow_blockers(wf, (path.name,), skip, secrets_ok=True):
            needs_secret_flag.append(path.name)  # runnable only with --allow-missing-secrets (secrets unset)
        elif items:
            blocked[path.name] = items
        else:
            runnable.append(path.name)
    return {
        "runnable": runnable,
        "runnable_with_missing_secrets": needs_secret_flag,
        "partially_hosted_only": partial,
        "hosted_only": hosted_only,
        "local_platform_only": local_platform_only,
        "blocked": blocked,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = classify()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        total = (
            len(report["runnable"]) + len(report["runnable_with_missing_secrets"])
            + len(report["hosted_only"]) + len(report["local_platform_only"]) + len(report["blocked"])
        )  # fmt: skip
        print(
            f"workflows: {total}; runnable: {len(report['runnable'])}; "
            f"runnable with --allow-missing-secrets: {len(report['runnable_with_missing_secrets'])}; "
            f"hosted-only: {len(report['hosted_only'])}; blocked: {len(report['blocked'])}"
        )
        for name in report["runnable_with_missing_secrets"]:
            print(f"  secrets-unset {name}")
        for name, jobs in report["partially_hosted_only"].items():
            for job, reason in jobs.items():
                print(f"  hosted-only-job {name}::{job}: {reason}")
        for name, reason in report["local_platform_only"].items():
            print(f"  local-platform-only {name}: {reason}")
        for name, reason in report["hosted_only"].items():
            print(f"  hosted-only  {name}: {reason}")
        for name, items in report["blocked"].items():
            print(f"  blocked      {name}")
            for item in items:
                print(f"      {item}")
    return 1 if report["blocked"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
