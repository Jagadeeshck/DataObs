#!/usr/bin/env python3
"""Derive Console evidence category results from this run's real outputs.

Prints one ``CATEGORY=STATUS`` line per category for ``write_evidence_envelope.py --test-result``.
A category is ``pass`` only when its result file exists and shows an executed, passing,
non-skipped result; a missing result is ``not_run`` and never ``pass``.
"""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

BROWSERS = ("chromium", "firefox", "webkit")
POLICY_GATES = ("team-boundaries", "generated-artifacts", "docs-links", "capability-ledger", "migration-immutability")
WIDTHS = ("320", "375", "768", "1024", "1440")


def exit_status(run_dir: Path, name: str) -> str:
    path = run_dir / "status" / f"{name}.exit"
    if not path.is_file():
        return "not_run"
    return "pass" if path.read_text(encoding="utf-8").strip() == "0" else "fail"


def junit_status(path: Path) -> tuple[str, list[ET.Element]]:
    """Return (status, testcases); passing requires >=1 case and no failure/error/skip."""
    if not path.is_file():
        return "not_run", []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return "fail", []
    cases = root.findall(".//testcase")
    if not cases:
        return "fail", []
    bad = any(case.find(tag) is not None for case in cases for tag in ("failure", "error", "skipped"))
    suites = list(root.iter("testsuite"))
    bad = bad or any(int(s.get(key, "0")) for s in suites for key in ("failures", "errors", "skipped"))
    return ("fail" if bad else "pass"), cases


def combine(*statuses: str) -> str:
    if "fail" in statuses:
        return "fail"
    if "not_run" in statuses:
        return "not_run"
    return "pass"


def derive(run_dir: Path) -> dict[str, str]:
    results = {name: exit_status(run_dir, name) for name in ("typecheck", "lint", "format")}
    results["unit"] = junit_status(run_dir / "console-junit.xml")[0]
    assets = run_dir / "production-assets.txt"
    assets_status = "pass" if assets.is_file() and assets.stat().st_size > 0 else "not_run"
    results["build"] = combine(exit_status(run_dir, "build"), exit_status(run_dir, "bundle"), assets_status)

    status, cases = junit_status(run_dir / "playwright.xml")
    text = (run_dir / "playwright.xml").read_text(encoding="utf-8", errors="ignore").lower() if cases else ""
    browsers = "pass" if all(b in text for b in BROWSERS) else ("not_run" if status == "not_run" else "fail")
    results["browser"] = combine(status, browsers)
    axe_cases = [c for c in cases if "accessible" in (c.get("name") or "").lower()]
    widths = all(f"shared release shell is accessible at {w}px" in text for w in WIDTHS)
    axe = "pass" if axe_cases and widths else ("not_run" if status == "not_run" else "fail")
    results["accessibility"] = combine(status, axe)
    # Every policy gate is mandatory; a missing marker keeps the category from passing.
    results["policy"] = combine(*(exit_status(run_dir, f"policy-{n}") for n in POLICY_GATES))
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    for category, status in derive(args.run_dir).items():
        print(f"{category}={status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
