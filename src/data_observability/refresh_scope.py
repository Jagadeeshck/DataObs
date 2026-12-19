"""Per-call deferred Elasticsearch refresh scope for the OpenLineage projection.

Inside a scope, writes use ``refresh=False`` and record the (server-resolved,
tenant-suffixed) index name. The scope refreshes the recorded indices once, so
the caller still gets read-after-write without one ``wait_for`` per document.
Outside a scope behaviour is unchanged (``refresh="wait_for"``).
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional, Set, Union

_PENDING: ContextVar[Optional[Set[str]]] = ContextVar("dataobs_pending_refresh", default=None)


def refresh_arg_for(index: str) -> Union[bool, str]:
    pending = _PENDING.get()
    if pending is None:
        return "wait_for"
    pending.add(index)
    return False


def flush(es: Any) -> None:
    pending = _PENDING.get()
    if pending:
        indices = sorted(pending)
        pending.clear()
        es.indices.refresh(index=indices)


@contextmanager
def deferred_refresh(es: Any) -> Iterator[None]:
    if _PENDING.get() is not None:
        yield
        return
    token = _PENDING.set(set())
    try:
        yield
    finally:
        try:
            flush(es)
        finally:
            _PENDING.reset(token)


def get_retrying_recovery(es: Any, attempts: int = 8, delay: float = 0.25, **kwargs: Any) -> Any:
    """``es.get`` that waits out a just-created index whose shard is still RECOVERING (503).

    Ingest now runs concurrently, so the first writes to a new tenant index can race its shard start-up.
    Only HTTP 503 is retried; NotFound and every other error propagate unchanged.
    """
    for attempt in range(attempts):
        try:
            return es.get(**kwargs)
        except Exception as exc:
            if getattr(exc, "status_code", None) != 503 or attempt == attempts - 1:
                raise
            time.sleep(delay)
