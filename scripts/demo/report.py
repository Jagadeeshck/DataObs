"""Turn a demo results.json into a markdown report.
python -m scripts.demo.report --results run-output/results.json --out run-output/report.md
The report only restates what results.json contains; it never upgrades a classification.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from scripts.demo.lib.results import redact

ORDER = ["Captured", "Partial", "Not captured", "Not determined (harness)"]
STATE_NOTE = {
    "measured": "measured value",
    "measured_zero": "measured zero (a real 0)",
    "missing": "MISSING (no data; not zero)",
    "stale": "STALE (old data; not zero)",
    "unknown": "UNKNOWN (product says it cannot tell)",
    "unavailable": "UNAVAILABLE",
    "partial": "partial",
    "error": "ERROR",
}


def cell(value: Any, limit: int = 160) -> str:
    text = redact(" ".join(str(value if value is not None else "-").split()))
    text = text.replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def join(items: list[str]) -> str:
    return "<br>".join(cell(i, 120) for i in items) if items else "none"


def counts_line(counts: dict[str, int]) -> str:
    return (
        f"Captured {counts['captured']}, Partial {counts['partial']}, "
        f"Not captured {counts['not_captured']}, Not determined (harness) {counts['not_determined']}"
    )


def label(entry: dict[str, Any]) -> str:
    if entry.get("unsupported_per_ledger") and entry["classification"] in ("Partial", "Not captured"):
        return f"{entry['classification']} (expected, per ledger)"
    return entry["classification"]


def evidence_lines(entry: dict[str, Any]) -> list[str]:
    out = []
    for ev in entry.get("evidence", []):
        out.append(f"- `{ev['kind']}` `{cell(ev['ref'], 100)}`: {cell(ev['excerpt'], 300)}")
    return out


def signal_table(signals: list[dict[str, Any]]) -> list[str]:
    rows = [
        "| ID | Signal | Classification | State | Zero vs missing | Found at (Console / API / index) | Owner |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in signals:
        found = s["found_where"]
        where = "<br>".join(
            [
                f"Console: {join(found['console_routes'])}",
                f"API: {join(found['api_paths'])}",
                f"ES: {join(found['indices'])}",
            ]
        )
        rows.append(
            f"| {s['id']} | {cell(s['name'])} | {label(s)} | {STATE_NOTE.get(s['state_observed'], s['state_observed'])} "
            f"| {s['measured_zero_vs_missing']} | {where} | {cell(s.get('owner_team'))} |"
        )
    return rows


def fault_table(faults: list[dict[str, Any]]) -> list[str]:
    rows = [
        "| ID | Fault | Classification | Detected in (s) | Recovered | Signals | Owner | Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f in faults:
        latency = f.get("detection_latency_s")
        rows.append(
            f"| {f['id']} | {cell(f['name'])} | {f['classification']} | {'not detected' if latency is None else latency} "
            f"| {'yes' if f['recovered'] else 'no'} | {cell(', '.join(f['signal_ids']))} | {cell(f.get('owner_team'))} "
            f"| {cell(f['reason'], 200)} |"
        )
    return rows


def ingest_banner(run: dict[str, Any]) -> list[str]:
    if run.get("ingest_profile") != "reduced":
        return []
    lines = ["> [!WARNING]", "> **REDUCED INGEST PROFILE.** Pipeline and OpenLineage rates were lowered for this run."]
    for finding in run.get("known_findings", []):
        lines.append(f"> {finding['statement']}")
    return [*lines, ""]


def scope_section(doc: dict[str, Any]) -> list[str]:
    controls = doc.get("scope_controls", [])
    if not controls:
        return []
    lines = [
        "## Scope positive controls",
        "",
        "| Control | Path | Tenant / environment | Result | Negative control | Note |",
        "|---|---|---|---|---|---|",
    ]
    for c in controls:
        lines.append(
            f"| {c['id']} | {cell(c['path'], 60)} | {c['tenant']} / {c['environment']} | {c['result']} "
            f"| {c.get('negative_control', 'n/a')} | {cell(c.get('note'), 200)} |"
        )
    weak = [c["id"] for c in controls if c.get("kind") == "scope_accepted_only"]
    if weak:
        lines += [
            "",
            "Scope accepted only (HTTP 2xx, no harness-created record, so an empty answer is not proven in scope): "
            + ", ".join(weak)
            + ".",
        ]
    return [*lines, ""]


def probe_section(doc: dict[str, Any]) -> list[str]:
    probes = doc.get("product_probes", [])
    if not probes:
        return []
    lines = [
        "## Product route probes",
        "",
        "Pass/fail checks of specific routes. They are separate from the signal classifications above.",
        "",
        "| Probe | Check | Result | Note |",
        "|---|---|---|---|",
    ]
    for p in probes:
        lines.append(f"| {p['id']} | {cell(p['title'])} | {p['result']} | {cell(p['note'], 300)} |")
    return [*lines, ""]


def retest_section(doc: dict[str, Any]) -> list[str]:
    tests = doc.get("retests", [])
    if not tests:
        return []
    lines = ["## Re-tests against this build", "", "| Finding | Result | Detail |", "|---|---|---|"]
    for t in tests:
        lines.append(f"| {cell(t['id'], 60)} | {cell(t['result'], 60)} | {cell(t.get('detail'), 300)} |")
    return [*lines, ""]


def build_report(doc: dict[str, Any]) -> str:
    run, summary = doc["run"], doc["summary"]
    lines = [
        "# DataObs end-to-end demo report",
        "",
        "> Dev-auth demo evidence. Not a release authorization, not independent verification, and not evidence for the",
        "> OIDC tenant-isolation claim. No capability is labelled supported by this report.",
        "",
        *ingest_banner(run),
        "## Run",
        "",
        f"- Run id: `{run['run_id']}` ({run['mode']}, profile `{run['profile']}`, "
        f"ingest profile `{run.get('ingest_profile', 'normal')}`)",
        f"- Commit `{run['commit_sha']}` on `{run['branch']}`",
        f"- Workflow run: {run.get('workflow_run_id') or 'n/a'} attempt {run.get('run_attempt') or 'n/a'}",
        f"- DataObs {run.get('dataobs_version', 'unknown')}, Elasticsearch {run.get('elasticsearch_version', 'unknown')}",
        f"- Started {run['started_at']}, finished {run['finished_at']}",
        f"- Auth mode `{run['auth_mode']}`, release_authorization `{str(run['release_authorization']).lower()}`, "
        f"independent_verification `{str(run['independent_verification']).lower()}`",
        "",
        "## Summary",
        "",
        f"- Signals: {counts_line(summary['signals'])}",
        f"- Faults: {counts_line(summary['faults'])}",
        f"- Tenant isolation (dev-auth pinning): {doc['isolation']['result']}, "
        f"{doc['isolation']['northstar_leaks']} leaks across {doc['isolation']['checked_surfaces']} surfaces",
        "",
    ]
    for group, title in (("pipeline", "Pipeline signals"), ("platform", "Platform signals")):
        items = [s for s in doc["signals"] if s["group"] == group]
        lines += [f"## {title}", ""] + (signal_table(items) if items else ["No signals in this group."]) + [""]
    lines += scope_section(doc) + probe_section(doc) + retest_section(doc)
    lines += ["## Faults", ""] + (fault_table(doc["faults"]) if doc["faults"] else ["No faults."]) + [""]
    lines += ["## Missing, stale and unknown versus measured zero", ""]
    special = [s for s in doc["signals"] if s["state_observed"] in ("missing", "stale", "unknown", "unavailable")]
    conflated = [s for s in doc["signals"] if s["measured_zero_vs_missing"] == "conflated"]
    zeros = [s for s in doc["signals"] if s["state_observed"] == "measured_zero"]
    lines += [f"- Conflated zero and missing by the product: {', '.join(s['id'] for s in conflated) or 'none'}"]
    lines += [f"- Measured zero (real 0): {', '.join(s['id'] for s in zeros) or 'none'}"]
    for s in special:
        lines.append(f"- {s['id']} {cell(s['name'])}: {STATE_NOTE[s['state_observed']]}")
    lines.append("")
    expected = [s for s in doc["signals"] if s.get("unsupported_per_ledger")]
    lines += ["## Expected gaps per ledger", ""]
    if expected:
        lines.append("These signals are not claimed by `docs/product/capability-ledger.yaml`. They are not defects.")
        lines.append("")
        for s in expected:
            lines.append(
                f"- {s['id']} {cell(s['name'])}: {s['classification']} (ledger {', '.join(s['ledger_ids']) or 'n/a'})"
            )
    else:
        lines.append("None.")
    lines.append("")
    lines += ["## Ranked gap list", ""]
    if doc["gaps"]:
        lines += ["| Rank | ID | Gap | Impact | Owner team | Smallest fix |", "|---|---|---|---|---|---|"]
        for g in doc["gaps"]:
            lines.append(
                f"| {g['rank']} | {g['id']} | {cell(g['title'])} | {g['impact']} | {cell(g['owner_team'])} "
                f"| {cell(g['smallest_fix'], 200)} |"
            )
    else:
        lines.append("No gaps recorded.")
    lines += ["", "## Detail and evidence", ""]
    for kind, items in (("Signal", doc["signals"]), ("Fault", doc["faults"])):
        for e in sorted(items, key=lambda x: ORDER.index(x["classification"])):
            lines += [f"### {kind} {e['id']}: {cell(e['name'])} ({label(e)})", "", f"Reason: {cell(e['reason'], 400)}"]
            if e.get("owner_team"):
                lines.append(f"Owner: {cell(e['owner_team'])}. Smallest fix: {cell(e.get('smallest_fix'), 300)}")
            if e.get("skipped_reason"):
                lines.append(f"Not determined because: {cell(e['skipped_reason'])}")
            if kind == "Signal":
                exp = e["expected_where"]
                lines.append(
                    f"Expected at: Console {join(exp['console_routes'])}; API {join(exp['api_paths'])}; ES {join(exp['indices'])}"
                )
            lines += evidence_lines(e) + [""]
    arts = doc["artifacts"]
    lines += [
        "## Artifacts",
        "",
        f"- Screenshots: `{arts['screenshots_dir']}` (hosted runs upload them as workflow artifacts)",
        f"- Logs: `{arts['logs_dir']}`",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    doc = json.loads(args.results.read_text())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(build_report(doc))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
