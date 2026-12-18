"""Classification of demo signals. DataObs is only read; this module never invents a signal."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

CAPTURED, PARTIAL, NOT_CAPTURED, SKIPPED = "Captured", "Partial", "Not captured", "Skipped"
NON_MEASURED_STATES = {"missing", "stale", "unknown", "unavailable", "error"}
_STATE_WORDS = {
    "unavailable": "unavailable",
    "unknown": "unknown",
    "stale": "stale",
    "missing": "missing",
    "error": "error",
}


@dataclass
class Probe:
    """Outcome of reading one API path or one Elasticsearch index."""

    kind: str  # api | es_query
    ref: str
    ok: bool  # request succeeded (HTTP 2xx / index query ran)
    text: str = ""  # lower-cased serialised body used for term matching
    doc_count: int = 0
    state: str = "measured"  # state label reported by the product, see payload_state()


@dataclass
class Observation:
    api: list[Probe] = field(default_factory=list)
    es: list[Probe] = field(default_factory=list)
    console_ok: bool | None = None  # None: console not checked


def payload_state(payload: Any) -> str:
    """Read the product's own state label. A bare number is `measured` (or `measured_zero` when 0)."""
    if isinstance(payload, Mapping):
        for key in ("state", "status", "data_state", "freshness_state"):
            value = payload.get(key)
            if isinstance(value, str) and value.lower() in _STATE_WORDS:
                return _STATE_WORDS[value.lower()]
        if payload.get("reason_code") == "authoritative_evidence_unavailable":
            return "unavailable"
    return "measured"


def _matches(probe: Probe, terms: Iterable[str]) -> bool:
    return probe.ok and probe.state == "measured" and any(t.lower() in probe.text for t in terms)


def classify_signal(obs: Observation, terms: list[str], unsupported_per_ledger: bool = False) -> dict[str, Any]:
    """Captured: an API surface returns a measured payload that names the demo entity.
    Partial: raw evidence exists (ES doc, non-measured API state, API 2xx without the entity).
    Not captured: nothing found anywhere checked."""
    api_hits = [p for p in obs.api if _matches(p, terms)]
    es_hits = [p for p in obs.es if p.ok and p.doc_count > 0]
    api_ok = [p for p in obs.api if p.ok]
    states = {p.state for p in obs.api if p.ok} - {"measured"}
    if api_hits:
        cls, state, reason = CAPTURED, "measured", "API payload names the demo entity with a measured state"
        if obs.console_ok is False:
            cls, reason = PARTIAL, "API captured, Console route empty or errored"
    elif es_hits or states or api_ok:
        cls = PARTIAL
        if states:
            state = sorted(states)[0]
            reason = f"API reports state {state}; raw ES docs: {sum(p.doc_count for p in es_hits)}"
        elif es_hits:
            state, reason = "partial", "Raw ES documents exist but no API payload names the demo entity"
        else:
            state, reason = "partial", "API answers but does not mention the demo entity"
    else:
        cls, state, reason = NOT_CAPTURED, "missing", "No API payload or ES document found"
    if unsupported_per_ledger and cls != CAPTURED:
        reason += " (expected gap per ledger / known-limitations)"
    return {"classification": cls, "state_observed": state, "reason": reason}


def zero_vs_missing(baseline_value: Any, fault_value: Any) -> str:
    """`distinct` when a gap is reported as a non-measured state or null, `conflated` when it shows numeric 0."""
    if fault_value in (None, "") or (isinstance(fault_value, str) and fault_value.lower() in NON_MEASURED_STATES):
        return "distinct"
    if isinstance(fault_value, (int, float)) and fault_value == 0 and baseline_value not in (0, None):
        return "conflated"
    return "n/a"


def classify_fault(
    before: Mapping[str, str], after: Mapping[str, str], terms: list[str], recovered: bool
) -> dict[str, Any]:
    """Detected = some surface text changed after injection AND mentions an expected term that was absent before."""
    changed = [k for k in after if after[k] != before.get(k, "")]
    hit = [
        k
        for k in changed
        if any(t.lower() in after[k].lower() and t.lower() not in before.get(k, "").lower() for t in terms)
    ]
    if hit:
        cls, reason = CAPTURED, f"expected term appeared after injection on {len(hit)} surface(s)"
    elif changed:
        cls, reason = PARTIAL, f"{len(changed)} surface(s) changed, none carries an expected term"
    else:
        cls, reason = NOT_CAPTURED, "no surface changed after injection"
    if not recovered:
        reason += "; baseline did not recover after restore"
    return {"classification": cls, "reason": reason, "surfaces": hit or changed}
