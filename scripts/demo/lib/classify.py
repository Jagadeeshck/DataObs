"""Classification of demo signals. DataObs is only read; this module never invents a signal."""

from __future__ import annotations

import json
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
    payload: Any = None  # parsed JSON body, used for entity-record and nested-state checks
    matched: str = ""  # snippet of the matched entity record (evidence)


@dataclass
class Observation:
    api: list[Probe] = field(default_factory=list)
    es: list[Probe] = field(default_factory=list)
    console_ok: bool | None = None  # None: console not checked


_STATE_KEYS = ("state", "status", "data_state", "freshness_state")
_STATE_RANK = ["unavailable", "error", "unknown", "missing", "stale"]
_ENTITY_KEYS = (
    "id", "name", "pathway_id", "job_id", "job_name", "run_id", "dataset", "dataset_id", "group", "group_id",
    "consumer_group", "topic", "index", "table", "asset_id", "entity", "entity_id", "service", "pipeline",
)  # fmt: skip


def _is_time_key(key: str) -> bool:
    k = key.lower().rsplit(".", 1)[-1]
    return (
        k in ("ts", "age", "at")
        or k.endswith(("time", "_at", "timestamp", "_ts", "date", "_age"))
        or any(h in k for h in ("updated", "generated"))
    )


def _walk(payload: Any):
    """Yield every mapping nested in payload."""
    if isinstance(payload, Mapping):
        yield payload
        for value in payload.values():
            yield from _walk(value)
    elif isinstance(payload, list):
        for value in payload:
            yield from _walk(value)


def payload_state(payload: Any) -> str:
    """Product state label, searched through nested objects. Worst non-measured state wins; else `measured`."""
    found: set[str] = set()
    for node in _walk(payload):
        for key in _STATE_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.lower() in _STATE_WORDS:
                found.add(_STATE_WORDS[value.lower()])
        if node.get("reason_code") == "authoritative_evidence_unavailable" and not any(
            isinstance(node.get(k), str) and node[k].lower() in _STATE_WORDS for k in _STATE_KEYS
        ):
            found.add("unavailable")
    for word in _STATE_RANK:
        if word in found:
            return word
    return "measured"


def _numeric_leaves(node: Any, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(node, Mapping):
        for key, value in node.items():
            out.update(_numeric_leaves(value, f"{prefix}.{key}"))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            out.update(_numeric_leaves(value, f"{prefix}[{i}]"))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out[prefix] = float(node)
    return out


def entity_record(payload: Any, terms: Iterable[str], tenant: str | None = None) -> str:
    """Snippet of the first non-empty record whose id/name-like field contains a demo entity term, else ''.
    A record carrying another tenant_id never matches. Echoed query/filter keys are not entity fields."""
    wanted = [t.lower() for t in terms]
    for node in _walk(payload):
        if len(node) < 2:
            continue
        owner = node.get("tenant_id") or node.get("tenant")
        if tenant and isinstance(owner, str) and owner != tenant:
            continue
        for key in _ENTITY_KEYS:
            value = node.get(key)
            if isinstance(value, str) and any(t in value.lower() for t in wanted):
                return json.dumps(node, sort_keys=True, default=str)[:300]
    return ""


def _matches(probe: Probe, terms: Iterable[str], tenant: str | None = None) -> bool:
    if not (probe.ok and probe.state == "measured"):
        return False
    probe.matched = entity_record(probe.payload, terms, tenant)
    return bool(probe.matched)


def _all_zero(snippet: str) -> bool:
    try:
        leaves = [v for k, v in _numeric_leaves(json.loads(snippet)).items() if not _is_time_key(k)]
    except ValueError:
        return False
    return bool(leaves) and all(v == 0 for v in leaves)


def classify_signal(
    obs: Observation, terms: list[str], unsupported_per_ledger: bool = False, tenant: str | None = None
) -> dict[str, Any]:
    """Captured: an API surface returns a measured payload that names the demo entity.
    Partial: raw evidence exists (ES doc, non-measured API state, API 2xx without the entity).
    Not captured: nothing found anywhere checked."""
    api_hits = [p for p in obs.api if _matches(p, terms, tenant)]
    es_hits = [p for p in obs.es if p.ok and p.doc_count > 0]
    api_ok = [p for p in obs.api if p.ok]
    states = {p.state for p in obs.api if p.ok} - {"measured"}
    if api_hits and all(_all_zero(p.matched) for p in api_hits):
        cls, state = PARTIAL, "partial"
        reason = "Entity record has only zero values; a measured zero cannot be told from a missing measurement"
    elif api_hits:
        cls, state, reason = CAPTURED, "measured", "API payload holds a non-empty record for the demo entity"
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


def _leaves(text: str) -> dict[str, Any]:
    """Comparable leaves of a surface, time-like keys removed. Non-JSON text is one leaf."""
    try:
        data = json.loads(text)
    except ValueError:
        return {"": text}
    out: dict[str, Any] = {}

    def visit(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                if not _is_time_key(str(k)):
                    visit(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                visit(v, f"{path}[{i}]")
        else:
            out[path] = node

    visit(data, "")
    return out


def fault_zero_vs_missing(before: Mapping[str, str], after: Mapping[str, str]) -> str:
    """`conflated` when a previously non-zero value now reads 0, `distinct` when it reads null/absent or a
    non-measured state, else `n/a`."""
    verdict = "n/a"
    for key, text in after.items():
        old, new = _leaves(before.get(key, "")), _leaves(text)
        for path, was in old.items():
            if isinstance(was, (int, float)) and not isinstance(was, bool) and was != 0:
                now = new.get(path)
                kind = zero_vs_missing(was, now)
                if kind == "conflated":
                    return "conflated"
                if kind == "distinct" or path not in new:
                    verdict = "distinct"
        try:
            if payload_state(json.loads(text)) != "measured":
                verdict = "distinct" if verdict == "n/a" else verdict
        except ValueError:
            pass
    return verdict


def classify_fault(
    before: Mapping[str, str],
    after: Mapping[str, str],
    terms: list[str],
    recovered: bool,
    entity_terms: Iterable[str] = ("orders",),
    expects_gap: bool = False,
) -> dict[str, Any]:
    """Detected = a surface changed in a non-time value AND newly carries an expected term AND is tied to the
    demo entity. A gap fault (expects_gap) that shows numeric 0 is Partial: the gap must read missing/stale."""
    entities = [e.lower() for e in entity_terms]
    changed = [k for k in after if _leaves(after[k]) != _leaves(before.get(k, ""))]
    hit = [
        k
        for k in changed
        if any(e in after[k].lower() for e in entities)
        and any(t.lower() in after[k].lower() and t.lower() not in before.get(k, "").lower() for t in terms)
    ]
    zv = fault_zero_vs_missing(before, after)
    if hit and expects_gap and zv == "conflated":
        cls, reason = PARTIAL, "gap reported as numeric 0, not missing/stale"
    elif hit:
        cls, reason = CAPTURED, f"expected term appeared on {len(hit)} entity-scoped surface(s) with changed values"
    elif changed:
        cls, reason = PARTIAL, f"{len(changed)} surface(s) changed, none entity-scoped with an expected term"
    else:
        cls, reason = NOT_CAPTURED, "no surface changed after injection"
    if not recovered:
        reason += "; baseline did not recover after restore"
    return {"classification": cls, "reason": reason, "surfaces": hit or changed, "measured_zero_vs_missing": zv}
