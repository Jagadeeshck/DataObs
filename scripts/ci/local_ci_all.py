#!/usr/bin/env python3
"""Run every runnable GitHub Actions workflow in local Docker, sequentially, with one summary.

Usage: scripts/ci/local_ci_all.py [--sha X | --working-tree] [--only F] [--skip F] [--input k=v] [--dry-run]

Per workflow (see scripts/ci/local_ci_coverage.py for the classification):
  hosted-only  not run: publishes, signs, releases or needs repository secrets
  callee-only  workflow_call-only file; runs inside the workflows that call it
  needs-input  workflow_dispatch-only with a required input that has no default and no --input
  not-run      ports stayed busy (another local CI run) after --busy-retries; never --allow-busy-ports
  success / failure / skipped  result of scripts/ci/local_ci.py
Event: pull_request if the workflow has it, else push, else workflow_dispatch.
Results are LOCAL evidence only (.local-ci/all-<stamp>/summary.{json,md}); they cannot certify a release.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/ci/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


local_ci = _load("local_ci")
coverage = _load("local_ci_coverage")
NOTE = "Local Docker run. Not hosted exact-SHA evidence; cannot certify a release."


def triggers(workflow: dict[str, Any]) -> list[str]:
    on = local_ci.workflow_on(workflow)
    if isinstance(on, str):
        return [on]
    return list(on) if isinstance(on, (dict, list)) else []


def choose_event(workflow: dict[str, Any]) -> str:
    events = triggers(workflow)
    for event in ("pull_request", "push"):
        if event in events:
            return event
    return "workflow_dispatch"


def classify(name: str, workflow: dict[str, Any]) -> str:
    if name in local_ci.HOSTED_ONLY_WORKFLOWS:
        return "hosted-only"
    events = triggers(workflow)
    if events and set(events) <= {"workflow_call"}:
        return "callee-only"
    return "runnable"


def dispatch_inputs(workflow: dict[str, Any], sha: str, given: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """workflow_dispatch inputs: declared defaults, target_sha, then --input; plus required ones still unset."""
    on = local_ci.workflow_on(workflow)
    declared = ((on or {}).get("workflow_dispatch") or {}).get("inputs") or {} if isinstance(on, dict) else {}
    values = {k: str(d["default"]).lower() if isinstance(d["default"], bool) else str(d["default"])
              for k, d in declared.items() if isinstance(d, dict) and d.get("default") is not None}  # fmt: skip
    if "target_sha" in declared:
        values["target_sha"] = sha
    values.update(given)
    missing = [k for k, d in declared.items() if isinstance(d, dict) and d.get("required") and k not in values]
    return values, missing


def run_workflow(name: str, args: argparse.Namespace, sha_args: list[str], run_id: str, inputs: dict[str, str]) -> dict:
    command = [sys.executable, str(ROOT / "scripts/ci/local_ci.py"), "--workflow", f".github/workflows/{name}"]
    command += sha_args + ["--event", args.event, "--run-id", run_id]
    for key, value in inputs.items():
        command += ["--input", f"{key}={value}"]
    if args.build_image:
        command.append("--build-image")
        args.build_image = False  # first run only
    if args.cold_cache:
        command.append("--cold-cache")
        args.cold_cache = False
    for attempt in range(args.busy_retries + 1):
        proc = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
        if proc.returncode != local_ci.BUSY_PORTS_EXIT:
            break
        if attempt < args.busy_retries:
            print(f"    ports busy; retry {attempt + 1}/{args.busy_retries} in {args.busy_wait}s", flush=True)
            time.sleep(args.busy_wait)
    else:
        return {"status": "not-run", "reason": "ports busy (another local CI run holds host ports)"}
    summary = ROOT / ".local-ci" / run_id / "summary.json"
    if not summary.is_file():
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-8:])
        return {"status": "failure", "reason": f"no summary.json (exit {proc.returncode}): {tail}"}
    results = json.loads(summary.read_text())["results"]
    failed = any(r["result"] == "failure" for r in results.values())
    return {"status": "failure" if failed else "success", "jobs": results, "run_dir": f".local-ci/{run_id}"}


def render_table(entries: list[dict[str, Any]]) -> str:
    lines = ["| workflow | event | status | detail |", "| --- | --- | --- | --- |"]
    for entry in entries:
        bad = ", ".join(f"{j}={r['result']}" for j, r in (entry.get("jobs") or {}).items() if r["result"] != "success")
        detail = entry.get("reason") or bad
        lines.append(f"| {entry['workflow']} | {entry.get('event', '')} | {entry['status']} | {detail} |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--sha", default="HEAD")
    target.add_argument("--working-tree", action="store_true")
    parser.add_argument("--only", action="append", default=[], help="workflow file name (repeatable)")
    parser.add_argument("--skip", action="append", default=[], help="workflow file name (repeatable)")
    parser.add_argument("--input", action="append", default=[], type=lambda s: tuple(s.split("=", 1)))
    parser.add_argument("--dry-run", action="store_true", help="print classification and event; no Docker")
    parser.add_argument("--build-image", action="store_true")
    parser.add_argument("--cold-cache", action="store_true")
    parser.add_argument("--busy-retries", type=int, default=20)
    parser.add_argument("--busy-wait", type=int, default=60, help="seconds between busy-port retries")
    args = parser.parse_args()
    given = dict(args.input)
    sha = local_ci.git("rev-parse", "HEAD" if args.working_tree else args.sha)
    sha_args = ["--working-tree"] if args.working_tree else ["--sha", sha]
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / ".local-ci" / f"all-{stamp}"
    entries: list[dict[str, Any]] = []
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        name = path.name
        if (args.only and name not in args.only) or name in args.skip:
            continue
        workflow = yaml.safe_load(path.read_text())
        status = classify(name, workflow)
        entry: dict[str, Any] = {"workflow": name, "status": status}
        if status == "hosted-only":
            entry["reason"] = local_ci.HOSTED_ONLY_WORKFLOWS[name]
        elif status == "callee-only":
            entry["reason"] = "workflow_call only; runs inside its callers"
        else:
            args.event = choose_event(workflow)
            entry["event"] = args.event
            inputs, missing = {}, []
            if args.event == "workflow_dispatch":
                inputs, missing = dispatch_inputs(workflow, sha, given)
            blockers = coverage.blockers(path)
            if blockers:
                entry.update(status="blocked", reason="; ".join(blockers))
            elif missing:
                entry.update(
                    status="needs-input", reason=f"required inputs without value: {missing}; pass --input name=value"
                )
            elif args.dry_run:
                entry["status"] = "would-run"
            else:
                print(f"== {name} (event {args.event})", flush=True)
                run_id = f"local-all-{stamp}-{path.stem}"[:90]
                entry.update(run_workflow(name, args, sha_args, run_id, inputs))
                print(f"   {entry['status']}", flush=True)
        entries.append(entry)
    table = render_table(entries)
    print(table)
    if args.dry_run:
        return 1 if any(e["status"] == "blocked" for e in entries) else 0
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"evidence_kind": "local", "note": NOTE, "sha": sha, "workflows": entries}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    (out_dir / "summary.md").write_text(f"# Local CI, all workflows\n\n{NOTE}\n\nsha: `{sha}`\n\n{table}\n")
    print(f"summary: {out_dir.relative_to(ROOT)}/summary.json")
    return 1 if any(e["status"] in ("failure", "blocked") for e in entries) else 0


if __name__ == "__main__":
    sys.exit(main())
