#!/usr/bin/env python3
"""List a PR's failing checks, split into "also failing on main" and "new on this PR".

Usage: scripts/ci/pr_vs_main_failures.py <pr-number> [<pr-number> ...]
main's state = latest completed push run of each workflow on main (gh run list).
"""

import json
import subprocess
import sys


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def main_failures() -> tuple[set[tuple[str, str]], set[str]]:
    runs = json.loads(gh("run", "list", "--branch", "main", "--event", "push", "-L", "200",
                         "--json", "databaseId,workflowName,status,headSha"))  # fmt: skip
    latest: dict[str, dict] = {}
    for run in runs:
        if run["status"] == "completed" and run["workflowName"] not in latest:
            latest[run["workflowName"]] = run
    failed = set()
    for name, run in latest.items():
        jobs = json.loads(gh("run", "view", str(run["databaseId"]), "--json", "jobs"))["jobs"]
        failed |= {(name, j["name"]) for j in jobs if j["conclusion"] == "failure"}
    return failed, set(latest)


def pr_failures(number: str) -> set[tuple[str, str]]:
    checks = json.loads(gh("pr", "checks", number, "--json", "name,state,workflow"))
    return {(c["workflow"], c["name"]) for c in checks if c["state"] == "FAILURE"}


def main() -> None:
    baseline, ran_on_main = main_failures()
    for number in sys.argv[1:]:
        failing = pr_failures(number)
        unknown = sorted(f for f in failing - baseline if f[0] not in ran_on_main)
        new = sorted(f for f in failing - baseline if f[0] in ran_on_main)
        print(f"PR #{number}: {len(failing)} failing; {len(failing & baseline)} also failing on main; "
              f"{len(unknown)} with no main baseline (workflow not run on main); {len(new)} NEW")  # fmt: skip
        for workflow, job in new:
            print(f"  NEW         {workflow} / {job}")
        for workflow, job in unknown:
            print(f"  no-baseline {workflow} / {job}")


if __name__ == "__main__":
    main()
