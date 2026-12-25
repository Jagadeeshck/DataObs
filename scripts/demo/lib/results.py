"""Results model: redaction, counting and atomic JSON writing (schema: scripts/demo/schema/results.schema.json)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "dataobs-demo-results/1"
_REDACT = [
    (re.compile(r"(?i)bearer\s+[a-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (
        re.compile(r"(?i)(authorization|password|passwd|secret|token|api[_-]?key)(\"?\s*[:=]\s*\"?)[^\s\",}]+"),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
]
MAX_EXCERPT = 2048
INGEST_PROFILES = ("normal", "reduced")
F_API_INGEST = (
    "Finding F-API-INGEST (owners team-2 lineage + team-0 API runtime): at the normal pipeline ingest rate, "
    "pre-v1.0.2 builds stopped answering (/health, /readyz and /api/v1/auth/config timed out, the Console hung at its "
    "context screen). The cause was suspected, not shown by a retained trace: OpenLineage ingest doing serial "
    "Elasticsearch writes with refresh=wait_for on the event loop. v1.0.2 (PR #468) moved ingest off the event loop. "
    "This run used the REDUCED ingest profile, so its results neither confirm nor refute that fix; run the NORMAL "
    "profile and read signal S03."
)
NOT_DETERMINED = "Not determined (harness)"
KEYS = {
    "Captured": "captured",
    "Partial": "partial",
    "Not captured": "not_captured",
    NOT_DETERMINED: "not_determined",
}


def redact(text: str) -> str:
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


def evidence(kind: str, ref: str, body: str) -> dict[str, Any]:
    clean = redact(body)
    return {
        "kind": kind,
        "ref": redact(ref),
        "excerpt": clean[:MAX_EXCERPT],
        "sha256": hashlib.sha256(body.encode()).hexdigest(),
    }


def counts(items: list[dict[str, Any]]) -> dict[str, int]:
    out = {"captured": 0, "partial": 0, "not_captured": 0, "not_determined": 0}
    for item in items:
        out[KEYS[item["classification"]]] += 1
    return out


def validate_entry(entry: dict[str, Any], unsupported: bool = False) -> None:
    if entry["classification"] == NOT_DETERMINED and not entry.get("skipped_reason"):
        raise ValueError(f"{entry['id']}: {NOT_DETERMINED} requires skipped_reason")
    if entry["classification"] in ("Partial", "Not captured") and not entry.get("owner_team") and not unsupported:
        raise ValueError(f"{entry['id']}: owner_team required for {entry['classification']}")


def build(
    run: dict[str, Any],
    signals: list[dict[str, Any]],
    faults: list[dict[str, Any]],
    isolation: dict[str, Any],
    artifacts: dict[str, str],
    scope_controls: list[dict[str, Any]] | None = None,
    retests: list[dict[str, Any]] | None = None,
    product_probes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    run = {**run, "auth_mode": "dev-unauthenticated", "release_authorization": False, "independent_verification": False}
    run.setdefault("ingest_profile", "normal")
    if run["ingest_profile"] not in INGEST_PROFILES:
        raise ValueError(f"unknown ingest_profile {run['ingest_profile']!r}")
    if run["ingest_profile"] == "reduced":
        run["known_findings"] = [{"id": "F-API-INGEST", "owner_teams": ["team-2", "team-0"], "statement": F_API_INGEST}]
    for s in signals:
        validate_entry(s, s.get("unsupported_per_ledger", False))
    for f in faults:
        validate_entry(f)
    gaps = []
    for s in signals:
        if s["classification"] in ("Partial", "Not captured") and not s.get("unsupported_per_ledger"):
            gaps.append(
                {
                    "id": s["id"],
                    "title": s["name"],
                    "owner_team": s["owner_team"],
                    "smallest_fix": s.get("smallest_fix") or "see reason",
                    "impact": "high" if s["group"] == "pipeline" else "medium",
                    "signal_ids": [s["id"]],
                }
            )
    order = {"high": 0, "medium": 1, "low": 2}
    gaps.sort(key=lambda g: (order[g["impact"]], g["id"]))
    for rank, gap in enumerate(gaps, 1):
        gap["rank"] = rank
    return {
        "schema_version": SCHEMA_VERSION,
        "run": run,
        "summary": {"signals": counts(signals), "faults": counts(faults)},
        "signals": signals,
        "faults": faults,
        "isolation": isolation,
        "scope_controls": scope_controls or [],
        "retests": retests or [],
        "product_probes": product_probes or [],
        "gaps": gaps,
        "artifacts": artifacts,
    }


def write_atomic(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
    os.replace(tmp, path)
