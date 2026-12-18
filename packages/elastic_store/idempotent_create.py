"""Idempotent index creation that tolerates a concurrent creator."""

from __future__ import annotations

from typing import Any, Dict, Optional

from elasticsearch import ApiError, Elasticsearch


def _is_already_exists(exc: BaseException) -> bool:
    if not isinstance(exc, ApiError):
        return False
    body = getattr(exc, "body", None)
    if not isinstance(body, dict):
        return False
    error = body.get("error")
    return isinstance(error, dict) and error.get("type") == "resource_already_exists_exception"


def _first_mismatch(requested: Dict[str, Any], live: Dict[str, Any], path: str = "") -> Optional[str]:
    if "dynamic" in requested and str(requested["dynamic"]).lower() != str(live.get("dynamic", "true")).lower():
        return f"{path or '<root>'}.dynamic"
    req_props = requested.get("properties") or {}
    live_props = live.get("properties") or {}
    for name, req_field in req_props.items():
        field_path = f"{path}.{name}" if path else name
        live_field = live_props.get(name)
        if live_field is None:
            return field_path
        req_type = req_field.get("type", "object" if "properties" in req_field else None)
        live_type = live_field.get("type", "object" if "properties" in live_field else None)
        if req_type != live_type:
            return field_path
        nested = _first_mismatch(req_field, live_field, field_path)
        if nested:
            return nested
    return None


def create_index_idempotent(
    es: Elasticsearch,
    index: str,
    *,
    settings: Optional[Dict[str, Any]] = None,
    mappings: Optional[Dict[str, Any]] = None,
) -> bool:
    """Create ``index``; treat a lost creation race as success after verifying the mapping.

    Returns True if this call created the index, False if a peer did. Only
    ``resource_already_exists_exception`` is tolerated; any other error propagates.
    """
    kwargs: Dict[str, Any] = {"index": index}
    if settings is not None:
        kwargs["settings"] = settings
    if mappings is not None:
        kwargs["mappings"] = mappings
    try:
        es.indices.create(**kwargs)
        return True
    except Exception as exc:  # noqa: BLE001 - re-raised unless already-exists
        if not _is_already_exists(exc):
            raise
    if mappings:
        got = es.indices.get(index=index)
        live_index = next(iter(got.values())) if got else {}
        mismatch = _first_mismatch(mappings, live_index.get("mappings", {}) or {})
        if mismatch:
            raise RuntimeError(f"Index {index} already exists with incompatible mapping at field {mismatch}")
    return False
