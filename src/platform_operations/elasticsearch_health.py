"""Bounded, read-only Elasticsearch cluster health probe for the platform components view.

Only a status and a fixed reason code leave this module: never node names, index names, cluster names or raw
Elasticsearch error bodies. A failed probe is "unavailable" or "unknown", never healthy and never a measured zero.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from elasticsearch import ApiError, AuthenticationException, AuthorizationException, ConnectionTimeout, TransportError
from elasticsearch import ConnectionError as EsConnectionError

PROBE_TIMEOUT_SECONDS = 3.0
CACHE_TTL_SECONDS = 15.0

_CLUSTER_STATUS = {
    "green": ("healthy", "cluster_status_green"),
    "yellow": ("degraded", "cluster_status_yellow"),
    "red": ("unhealthy", "cluster_status_red"),
}


def _unknown(reason_code: str) -> dict[str, str]:
    return {"state": "unknown", "reason_code": reason_code}


def _classify(client: Any) -> dict[str, str]:
    try:
        response = client.options(request_timeout=PROBE_TIMEOUT_SECONDS, max_retries=0).cluster.health()
        body = response.body if hasattr(response, "body") else response
        status = str(body.get("status", "")).lower() if isinstance(body, dict) else ""
    except (AuthenticationException, AuthorizationException):
        return _unknown("elasticsearch_unauthorized")
    except ConnectionTimeout:
        return {"state": "unavailable", "reason_code": "elasticsearch_timeout"}
    except EsConnectionError:
        return {"state": "unavailable", "reason_code": "elasticsearch_unreachable"}
    except (ApiError, TransportError):
        return {"state": "unavailable", "reason_code": "elasticsearch_error"}
    except Exception:  # noqa: BLE001 - never surface exception text; report a fixed code
        return {"state": "unavailable", "reason_code": "elasticsearch_error"}
    if isinstance(body, dict) and body.get("timed_out") is True:
        return {"state": "unavailable", "reason_code": "elasticsearch_timeout"}
    if status in _CLUSTER_STATUS:
        state, reason = _CLUSTER_STATUS[status]
        return {"state": state, "reason_code": reason}
    return _unknown("elasticsearch_status_unrecognized")


class ElasticsearchHealthProbe:
    """Caches one probe result (success or failure) so the route cannot be used to hammer Elasticsearch."""

    def __init__(self, ttl_seconds: float = CACHE_TTL_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, dict[str, str]] | None = None

    def check(self, client_factory: Callable[[], Any] | None) -> dict[str, str]:
        if client_factory is None:
            return _unknown("elasticsearch_not_configured")
        with self._lock:
            now = self._clock()
            if self._cached is not None and now - self._cached[0] < self._ttl:
                return dict(self._cached[1])
            try:
                result = _classify(client_factory())
            except Exception:  # noqa: BLE001 - client construction failure
                result = {"state": "unavailable", "reason_code": "elasticsearch_error"}
            self._cached = (self._clock(), result)
            return dict(result)
