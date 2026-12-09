#!/usr/bin/env python3
"""Report which workflows the local CI runner can execute as written, and what blocks the rest.

Usage: scripts/ci/local_ci_coverage.py [--json]
Checks every .github/workflows/*.yml against local_ci.py's modelled job keys, step keys,
actions, shells and expression contexts/functions. Exit 1 if any workflow is not runnable.
"""

import argparse
import collections
import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_ci", ROOT / "scripts/ci/local_ci.py")
local_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_ci)

HANDLED_ACTIONS = {
    "actions/checkout", "actions/setup-python", "actions/setup-node", "pnpm/action-setup", "azure/setup-helm",
    "hashicorp/setup-terraform", "docker/setup-buildx-action", "aquasecurity/trivy-action",
    "raven-actions/actionlint", "actions/upload-artifact", "actions/download-artifact",
}  # fmt: skip
CTX = {"github": {}, "inputs": {}, "steps": {}, "needs": {}, "env": {}, "runner": {}, "job": {}}


def _strings(node):
    """Every string value (and key) in a parsed YAML node, unmodified."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def blockers(path: Path) -> list[str]:
    wf = yaml.safe_load(path.read_text())
    found = []
    for job_id, job in (wf.get("jobs") or {}).items():
        if "uses" in job:
            found.append(f"{job_id}: reusable workflow call ({job['uses']})")
            continue
        extra = set(job) - local_ci.JOB_KEYS
        if extra:
            found.append(f"{job_id}: job keys {sorted(extra)}")
        for step in job.get("steps", []) or []:
            extra = set(step) - local_ci.STEP_KEYS
            if extra:
                found.append(f"{job_id}: step keys {sorted(extra)}")
            uses = step.get("uses", "").split("@")[0]
            if uses and uses not in HANDLED_ACTIONS:
                found.append(f"{job_id}: action {uses}")
            if step.get("shell") not in (None, "bash"):
                found.append(f"{job_id}: shell {step['shell']}")
        for expr in (e for value in _strings(job) for e in re.findall(r"\$\{\{(.*?)\}\}", value, flags=re.S)):
            try:
                local_ci.Expr(expr, CTX, {"failed": False}).evaluate()
            except local_ci.Unsupported as error:
                found.append(f"{job_id}: expression {str(error)[:80]}")
    return sorted(set(found))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = {p.name: blockers(p) for p in sorted((ROOT / ".github/workflows").glob("*.yml"))}
    blocked = {name: items for name, items in report.items() if items}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        reasons = collections.Counter(re.sub(r"^[^:]+: ", "", b) for items in blocked.values() for b in items)
        print(f"workflows: {len(report)}; runnable as written: {len(report) - len(blocked)}; blocked: {len(blocked)}")
        for reason, count in reasons.most_common():
            print(f"  {count:3d}  {reason}")
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
