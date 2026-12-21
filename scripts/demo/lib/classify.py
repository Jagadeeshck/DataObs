"""Classification of demo signals. DataObs is only read; this module never invents a signal."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

CAPTURED, PARTIAL, NOT_CAPTURED = "Captured", "Partial", "Not captured"
# The probe, not the product, could not answer (invalid request, unresolved id, scope control failed, harness error,
# dry run, not reached). Never a product gap and never a pass. Replaces the former "Skipped" label.
NOT_DETERMINED = "Not determined (harness)"
SKIPPED = NOT_DETERMINED  # alias kept for older imports
HARNESS_INVALID_STATUS = (400, 405, 422)  # a request the harness built wrongly; the product never answered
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
    status: int | None = None  # HTTP status when the request reached the API, else None
    state: str = "measured"  # state label reported by the product, see payload_state()
    payload: Any = None  # parsed JSON body, used for entity-record and nested-state checks
    matched: str = ""  # snippet of the matched entity record (evidence)
    matched_node: Any = None  # the matched entity record itself, used for metric checks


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


def entity_node(payload: Any, terms: Iterable[str], tenant: str | None = None) -> Any:
    """First non-empty record whose id/name-like field contains a demo entity term, else None.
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
                return node
    return None


def entity_record(payload: Any, terms: Iterable[str], tenant: str | None = None) -> str:
    node = entity_node(payload, terms, tenant)
    return "" if node is None else json.dumps(node, sort_keys=True, default=str)[:300]


def metric_leaves(node: Any, fields: Iterable[str]) -> dict[str, Any]:
    """Non-null scalar leaves whose own key contains one of `fields`. Null/absent values are not measurements."""
    wanted = [f.lower() for f in fields]
    out: dict[str, Any] = {}

    def visit(value: Any, path: str) -> None:
        if isinstance(value, Mapping):
            for k, v in value.items():
                visit(v, f"{path}.{k}")
        elif isinstance(value, list):
            for i, v in enumerate(value):
                visit(v, f"{path}[{i}]")
        elif value is not None and value != "":
            key = path.rsplit(".", 1)[-1].split("[")[0].lower()
            if any(w in key for w in wanted):
                out[path] = value

    visit(node, "")
    return out


def _is_zero(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def _matches(probe: Probe, terms: Iterable[str], tenant: str | None = None) -> bool:
    if not (probe.ok and probe.state == "measured"):
        return False
    probe.matched_node = entity_node(probe.payload, terms, tenant)
    probe.matched = entity_record(probe.payload, terms, tenant)
    return probe.matched_node is not None


def harness_invalid(probe: Probe) -> bool:
    """True when the API rejected the request itself (422/400/405). The product never answered."""
    return (not probe.ok) and probe.status in HARNESS_INVALID_STATUS


def is_harness_invalid_text(text: str) -> bool:
    """Snapshot-text form of harness_invalid(): `http 422`, or `unresolved (http 422)`."""
    return len(text) < 64 and any(f"http {code}" in text for code in HARNESS_INVALID_STATUS)


def classify_signal(
    obs: Observation,
    terms: list[str],
    unsupported_per_ledger: bool = False,
    tenant: str | None = None,
    metric_fields: list[str] | None = None,
    failed_scope_controls: Iterable[str] = (),
) -> dict[str, Any]:
    """Captured: an API surface returns a measured payload whose demo-entity record holds a measured, non-zero
    value in one of the signal's metric fields. Partial: raw evidence exists, or the entity record has only
    null/absent (missing) or zero metric values. Not captured: nothing found anywhere checked."""
    api_hits = [p for p in obs.api if _matches(p, terms, tenant)]
    es_hits = [p for p in obs.es if p.ok and p.doc_count > 0]
    api_ok = [p for p in obs.api if p.ok]
    states = {p.state for p in obs.api if p.ok} - {"measured"}
    fields = metric_fields or []
    invalid = [p for p in obs.api if harness_invalid(p)]
    if not api_hits and invalid:
        refs = ", ".join(f"{p.ref} ({p.text})" for p in invalid[:3])
        return {
            "classification": NOT_DETERMINED,
            "state_observed": "unknown",
            "reason": f"Not determined: the API rejected the harness request ({refs}); no product conclusion",
        }
    failed = list(failed_scope_controls)
    if not api_hits and failed:
        return {
            "classification": NOT_DETERMINED,
            "state_observed": "unknown",
            "reason": "Not determined: the scope positive control failed for "
            + ", ".join(failed)
            + " (the same probe did not return data the harness created), so empty may mean wrong scope",
        }
    leaves = [metric_leaves(p.matched_node, fields) for p in api_hits]
    measured = [lv for lv in leaves if any(not _is_zero(v) for v in lv.values())]
    if api_hits and not measured and any(leaves):
        cls, state = PARTIAL, "partial"
        reason = "Entity record has only zero values; a measured zero cannot be told from a missing measurement"
    elif api_hits and not measured:
        cls, state = PARTIAL, "missing"
        reason = f"Entity record has no measured value for {fields}; null/absent is missing, not zero"
    elif api_hits:
        cls, state = CAPTURED, "measured"
        reason = "API payload holds an entity record with a measured value in " + ", ".join(sorted(measured[0])[:3])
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


def _field_values(text: str, field: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return metric_leaves(data, [field])


def _moved(before: str, after: str, rule: Mapping[str, Any]) -> bool:
    """True when the signal field named by `rule` moved the expected way. direction: up | down (numeric sum),
    change (any value differs), to (a string value from rule['values'] newly present in the field)."""
    old, new = _field_values(before, rule["field"]), _field_values(after, rule["field"])
    kind = rule.get("direction", "change")
    if kind == "to":
        wanted = [v.lower() for v in rule.get("values", [])]
        seen = {str(v).lower() for v in old.values()}
        return any(
            isinstance(v, str) and any(w in v.lower() and w not in " ".join(seen) for w in wanted) for v in new.values()
        )
    nums_old = [v for v in old.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    nums_new = [v for v in new.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if kind == "up":
        return bool(nums_new) and sum(nums_new) > sum(nums_old)
    if kind == "down":
        return bool(nums_old) and sum(nums_new) < sum(nums_old)
    return old != new and bool(new)


def classify_fault(
    before: Mapping[str, str],
    after: Mapping[str, str],
    detect: list[Mapping[str, Any]],
    recovered: bool,
    entity_terms: Iterable[str] = ("orders",),
    expects_gap: bool = False,
) -> dict[str, Any]:
    """Detected = on an entity-scoped surface, a named signal field moved in the expected direction (rules in
    `detect`). A gap fault (expects_gap) that shows numeric 0 is Partial: the gap must read missing/stale."""
    entities = [e.lower() for e in entity_terms]
    changed = [k for k in after if _leaves(after[k]) != _leaves(before.get(k, ""))]
    hit = [
        k
        for k in changed
        if any(e in after[k].lower() for e in entities) and any(_moved(before.get(k, ""), after[k], r) for r in detect)
    ]
    zv = fault_zero_vs_missing(before, after)
    if hit and expects_gap and zv == "conflated":
        cls, reason = PARTIAL, "gap reported as numeric 0, not missing/stale"
    elif hit:
        cls, reason = CAPTURED, f"expected signal field moved on {len(hit)} entity-scoped surface(s)"
    elif changed:
        cls, reason = PARTIAL, f"{len(changed)} surface(s) changed, no expected signal field moved"
    else:
        cls, reason = NOT_CAPTURED, "no surface changed after injection"
    if not recovered:
        reason += "; baseline did not recover after restore"
    return {"classification": cls, "reason": reason, "surfaces": hit or changed, "measured_zero_vs_missing": zv}
