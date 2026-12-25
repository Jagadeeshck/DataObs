"""DataObs readers (API + Elasticsearch). Elasticsearch is only read. The one writer is `post_api`, used by the route
probes (scripts/demo/verify/routes.py) for their own lineage events and impact analysis."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlencode

import requests

from scripts.demo.lib.classify import Probe, payload_state

TENANT = "acme-retail"
ENVIRONMENT = "development"  # DATAOBS_DEVELOPMENT_ENVIRONMENT in docker-compose.demo-pipeline.yml
DECOY = "northstar"
DEFAULT_CONTEXT = {"cluster_id": "demo-kafka", "group_id": "orders-enricher"}
_ID_KEYS = {
    "pathway_id": ("pathway_id", "id"),
    "stream_id": ("stream_id", "id", "topic_id"),
    "job_id": ("job_id", "id"),
    "run_id": ("run_id", "id"),
}
_DISCOVERY = {
    "pathway_id": "/api/v1/pathways",
    "stream_id": "/api/v1/streams",
    "job_id": "/api/v1/jobs",
    "run_id": "/api/v1/runs",
}


def first_id(payload: Any, keys: tuple[str, ...]) -> str | None:
    items = payload
    if isinstance(payload, dict):
        items = next((v for v in payload.values() if isinstance(v, list)), [payload])
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            for key in keys:
                if isinstance(item.get(key), str) and item[key]:
                    return item[key]
    return None


@dataclass
class Client:
    api_url: str
    es_url: str
    es_auth: tuple[str, str] | None = None
    timeout: float = 15.0
    # Circuit breaker: after `trip_after` consecutive failed API requests, skip API calls for `cooldown_s` and record
    # them as unavailable. An unresponsive API is still reported (state=unavailable); it just no longer costs a full
    # timeout per probe, which otherwise exhausted the hosted job budget (run 50341105301).
    trip_after: int = 3
    cooldown_s: float = 60.0
    _failures: int = 0
    _open_until: float = 0.0
    tenant: str = TENANT
    environment: str = ENVIRONMENT
    context: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CONTEXT))
    unresolved: dict[str, str] = field(default_factory=dict)  # template -> why an id placeholder was not filled
    seen_text: list[tuple[str, str]] = field(default_factory=list)  # (ref, text) for the isolation scan
    session: Any = field(default_factory=requests.Session)

    def scope_headers(self, environment: str | None = None) -> dict[str, str]:
        return {"X-DataObs-Tenant": self.tenant, "X-DataObs-Environment": environment or self.environment}

    def scoped(self, path: str, environment: str | None = None) -> str:
        """Add the explicit environment query parameter every probe carries (many routes require it)."""
        if "environment=" in path:
            return path
        return f"{path}{'&' if '?' in path else '?'}{urlencode({'environment': environment or self.environment})}"

    def get_api(self, path: str, environment: str | None = None) -> Probe:
        """GET with the demo tenant and environment sent explicitly (headers and `environment` query)."""
        return self._call(path, environment)

    def post_api(self, path: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> Probe:
        """POST with the same explicit scope and the same outcome model as `get_api`."""
        return self._call(path, None, body, headers)

    def _call(
        self,
        path: str,
        environment: str | None,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Probe:
        if time.monotonic() < self._open_until:
            return Probe(
                "api", path, False, text="request skipped: API unresponsive (circuit open)", state="unavailable"
            )
        url = self.api_url + self.scoped(path, environment)
        headers = {**self.scope_headers(environment), **(extra_headers or {})}
        try:
            if body is None:
                resp = self.session.get(url, headers=headers, timeout=self.timeout)
            else:
                resp = self.session.post(url, json=body, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            self._failures += 1
            if self._failures >= self.trip_after:
                self._open_until, self._failures = time.monotonic() + self.cooldown_s, 0
            return Probe("api", path, False, text=f"request failed: {type(exc).__name__}", state="error")
        self._failures = 0
        if resp.status_code // 100 != 2:
            return Probe(
                "api", path, False, text=f"http {resp.status_code}", status=resp.status_code, state="unavailable"
            )
        try:
            data = resp.json()
        except ValueError:
            data = resp.text
        text = json.dumps(data, sort_keys=True, default=str).lower() if not isinstance(data, str) else data.lower()
        self.seen_text.append((path, text))
        return Probe("api", path, True, text=text, status=resp.status_code, state=payload_state(data), payload=data)

    def timed_get(self, path: str, timeout: float) -> tuple[int | None, float]:
        start = time.monotonic()
        try:
            status: int | None = self.session.get(
                self.api_url + self.scoped(path), headers=self.scope_headers(), timeout=timeout
            ).status_code
        except requests.RequestException:
            status = None
        return status, time.monotonic() - start

    def es_probe(self, index: str, tenant: str = TENANT) -> Probe:
        body = {"size": 3, "query": {"bool": {"filter": [{"term": {"tenant_id": tenant}}]}}, "track_total_hits": True}
        try:
            resp = self.session.post(
                f"{self.es_url}/{index}/_search?ignore_unavailable=true&allow_no_indices=true",
                json=body,
                auth=self.es_auth,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            return Probe("es_query", index, False, text=f"request failed: {type(exc).__name__}", state="error")
        if resp.status_code // 100 != 2:
            return Probe("es_query", index, False, text=f"http {resp.status_code}", state="unavailable")
        data = resp.json().get("hits", {})
        total = data.get("total", {}).get("value", 0)
        text = json.dumps([h.get("_source", {}) for h in data.get("hits", [])], default=str).lower()
        self.seen_text.append((index, text))
        return Probe("es_query", index, True, text=text, doc_count=total)

    def resolve(self, template: str) -> str | None:
        """Fill {placeholders}; discover ids from list endpoints. None when an id cannot be found."""
        out = template
        for name in [p for p in _ID_KEYS if "{" + p + "}" in template]:
            if name not in self.context:
                found = None
                probe = self.get_api(_DISCOVERY[name])
                if probe.ok:
                    found = first_id(probe.payload, _ID_KEYS[name])
                if not found:
                    self.unresolved[template] = probe.text if not probe.ok else "empty list: no id to discover"
                    return None
                self.context[name] = found
        for key, value in self.context.items():
            out = out.replace("{" + key + "}", value)
        return None if "{" in out else out


def poll(
    fn: Callable[[], Any],
    done: Callable[[Any], bool],
    deadline_s: float,
    interval_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[Any, bool]:
    end = clock() + deadline_s
    while True:
        value = fn()
        if done(value):
            return value, True
        if clock() >= end:
            return value, False
        sleep(interval_s)
