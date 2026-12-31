#!/usr/bin/env python3
"""Fail unless a JUnit report proves that enough tests ran and none were skipped, failed or errored.

A required live-service job must never pass because its tests were skipped or never collected.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - the report is produced by this job's own pytest run


def check(path: str, min_tests: int) -> list[str]:
    try:
        root = ET.parse(path).getroot()  # noqa: S314
    except (OSError, ET.ParseError) as exc:
        return [f"cannot read JUnit report {path}: {exc}"]
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {
        key: sum(int(suite.get(key, 0)) for suite in suites) for key in ("tests", "skipped", "failures", "errors")
    }
    cases = list(root.iter("testcase"))
    skipped_cases = [
        case.get("classname", "") + "::" + case.get("name", "") for case in cases if case.find("skipped") is not None
    ]
    problems = []
    if totals["tests"] == 0 or not cases:
        problems.append("no tests ran")
    if totals["tests"] < min_tests:
        problems.append(f"{totals['tests']} tests ran; at least {min_tests} are required")
    if totals["skipped"] or skipped_cases:
        problems.append(f"skipped tests are not allowed: {skipped_cases or totals['skipped']}")
    if totals["failures"] or totals["errors"]:
        problems.append(f"{totals['failures']} failures and {totals['errors']} errors")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit")
    parser.add_argument("--min-tests", type=int, default=1)
    args = parser.parse_args(argv)
    problems = check(args.junit, max(args.min_tests, 1))
    for problem in problems:
        print(f"::error::{problem}", file=sys.stderr)
    if not problems:
        print(f"{args.junit}: all tests ran, none skipped")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
