#!/usr/bin/env python3
"""Run pip-audit and pnpm audit and write one exact-SHA dependency report.

Policy: any pip-audit finding fails; pnpm audit fails on high or critical findings (production dependencies).
A tool that cannot run or returns unparsable output yields status ``error``, never ``pass``.
"""

from __future__ import annotations

import argparse
import json
import subprocess  # noqa: S404
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

Runner = Callable[[Sequence[str], Path | None], tuple[int, str]]
PIP_COMMAND = ("pip-audit", "-r", "requirements.txt", "--format", "json", "--progress-spinner", "off")
PNPM_COMMAND = ("pnpm", "audit", "--prod", "--json")
CONSOLE = Path("ui/dataobs-console")


def run_command(command: Sequence[str], cwd: Path | None) -> tuple[int, str]:
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False, timeout=600)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, str(error)
    return done.returncode, done.stdout


def audit_pip(run: Runner) -> dict[str, Any]:
    code, out = run(PIP_COMMAND, None)
    try:
        deps = json.loads(out)["dependencies"]
        vulnerable = sorted(d["name"] for d in deps if d.get("vulns"))
    except (json.JSONDecodeError, KeyError, TypeError):
        return {"tool": "pip-audit", "status": "error", "exit_code": code}
    return {
        "tool": "pip-audit",
        "status": "fail" if vulnerable else "pass",
        "exit_code": code,
        "audited": len(deps),
        "vulnerable_packages": vulnerable,
    }


def audit_pnpm(run: Runner, directory: Path) -> dict[str, Any]:
    code, out = run(PNPM_COMMAND, directory)
    try:
        counts = json.loads(out)["metadata"]["vulnerabilities"]
        blocking = int(counts.get("high", 0)) + int(counts.get("critical", 0))
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return {"tool": "pnpm-audit", "status": "error", "exit_code": code}
    return {"tool": "pnpm-audit", "status": "fail" if blocking else "pass", "exit_code": code, "counts": counts}


def build_report(sha: str, repository: str, run: Runner = run_command, console: Path = CONSOLE) -> dict[str, Any]:
    results = [audit_pip(run), audit_pnpm(run, console)]
    statuses = {r["status"] for r in results}
    status = "pass" if statuses == {"pass"} else ("fail" if "fail" in statuses else "error")
    return {
        "schema_version": "1.0",
        "repository": repository,
        "sha": sha,
        "status": status,
        "policy": "pip-audit: any finding; pnpm audit --prod: high or critical",
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = build_report(args.sha, args.repository)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(report["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
