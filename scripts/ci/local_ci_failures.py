#!/usr/bin/env python3
"""Print the failing step and its last output lines for each failed job of a local CI run.

Usage: scripts/ci/local_ci_failures.py [.local-ci/<run>] [--lines N]
Defaults to the newest run under .local-ci/.
"""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run", nargs="?")
    parser.add_argument("--lines", type=int, default=15)
    args = parser.parse_args()
    run = Path(args.run) if args.run else max((ROOT / ".local-ci").glob("local-*"), key=lambda p: p.name)
    logs = run / "logs"
    summary = run / "summary.json"
    results = json.loads(summary.read_text())["results"] if summary.exists() else {}
    for log in sorted(logs.glob("*.log"), key=lambda p: p.stat().st_mtime):
        lines = log.read_text(errors="replace").splitlines()
        failures = [i for i, line in enumerate(lines) if re.match(r"--- failure \[", line)]
        if not failures and results.get(log.stem, {}).get("result") != "failure":
            continue
        print(f"=== {log.stem}")
        for index in failures:
            start = max(index - args.lines, 0)
            body = [line for line in lines[start:index] if not line.startswith("--- ")]
            print(lines[index])
            print("\n".join(line[:240] for line in body[-args.lines :]))
        if not failures:
            print("\n".join(lines[-args.lines :]))


if __name__ == "__main__":
    main()
