#!/usr/bin/env python3
"""Convert a JUnit XML report into the phase checks TSV. A skipped testcase is recorded as ``skip`` (never a pass)."""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - reports are produced by the test runner in this job
from pathlib import Path


def junit_checks(xml_text: str) -> list[tuple[str, str, str]]:
    root = ET.fromstring(xml_text)  # noqa: S314
    rows: list[tuple[str, str, str]] = []
    for case in root.iter("testcase"):
        name = re.sub(r"\s+", " ", f"{case.get('classname', '')} {case.get('name', '')}".strip())
        failure = case.find("failure") if case.find("failure") is not None else case.find("error")
        if case.find("skipped") is not None:
            state, detail = "skip", ""
        elif failure is not None:
            state, detail = "fail", re.sub(r"\s+", " ", (failure.get("message") or "")[:200])
        else:
            state, detail = "pass", ""
        rows.append((state, name, detail))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit", type=Path)
    parser.add_argument("--checks", required=True, type=Path)
    args = parser.parse_args(argv)
    rows = junit_checks(args.junit.read_text())
    with args.checks.open("a") as handle:
        for state, name, detail in rows:
            handle.write(f"{state}\t{name}\t{detail}\n")
    print(f"{len(rows)} testcases recorded", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
