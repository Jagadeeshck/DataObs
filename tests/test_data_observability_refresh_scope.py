import threading
from unittest.mock import MagicMock

import pytest

from src.api.es_store import ElasticsearchStore
from src.data_observability import store_extensions  # noqa: F401  (installs methods)
from src.data_observability.refresh_scope import deferred_refresh, flush, refresh_arg_for


def _store(tenant="t1"):
    store = ElasticsearchStore.__new__(ElasticsearchStore)
    store._es = MagicMock()
    store._tenant = tenant
    return store


def test_outside_scope_uses_wait_for():
    store = _store()
    store.upsert_dataobs_asset({"asset_id": "a"})
    assert store._es.index.call_args.kwargs["refresh"] == "wait_for"
    store._es.indices.refresh.assert_not_called()


def test_inside_scope_defers_and_refreshes_once_with_tenant_indices():
    store = _store("acme")
    with store.dataobs_refresh_scope():
        store.upsert_dataobs_asset({"asset_id": "a"})
        store.upsert_dataobs_asset({"asset_id": "b"})
        store.upsert_dataobs_job_run({"job_run_id": "r"})
        assert all(c.kwargs["refresh"] is False for c in store._es.index.call_args_list)
        store._es.indices.refresh.assert_not_called()
    store._es.indices.refresh.assert_called_once()
    indices = store._es.indices.refresh.call_args.kwargs["index"]
    assert indices == sorted(set(indices))
    assert indices and all(i.endswith("-acme") for i in indices)  # these helpers are tenant-suffixed


def test_exit_refresh_runs_when_body_raises():
    store = _store()
    with pytest.raises(RuntimeError):
        with store.dataobs_refresh_scope():
            store.upsert_dataobs_asset({"asset_id": "a"})
            raise RuntimeError("boom")
    store._es.indices.refresh.assert_called_once()
    assert refresh_arg_for("x") == "wait_for"  # scope fully reset


def test_flush_then_exit_does_not_refresh_same_index_twice():
    store = _store()
    with store.dataobs_refresh_scope():
        store.upsert_dataobs_asset({"asset_id": "a"})
        store.dataobs_flush_refresh()
        assert store._es.indices.refresh.call_count == 1
    assert store._es.indices.refresh.call_count == 1


def test_nested_scope_reuses_outer():
    es = MagicMock()
    with deferred_refresh(es):
        with deferred_refresh(es):
            refresh_arg_for("i1")
        es.indices.refresh.assert_not_called()
    es.indices.refresh.assert_called_once_with(index=["i1"])


def test_flush_without_scope_is_noop():
    es = MagicMock()
    flush(es)
    es.indices.refresh.assert_not_called()


def test_threads_do_not_share_pending():
    results = {}
    barrier = threading.Barrier(2)

    def run(name):
        es = MagicMock()
        with deferred_refresh(es):
            refresh_arg_for(f"idx-{name}")
            barrier.wait()
        results[name] = es.indices.refresh.call_args.kwargs["index"]

    threads = [threading.Thread(target=run, args=(n,)) for n in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == {"a": ["idx-a"], "b": ["idx-b"]}


def test_get_retries_only_on_503():
    from src.data_observability.refresh_scope import get_retrying_recovery

    class Err(Exception):
        def __init__(self, status):
            self.status_code = status

    es = MagicMock()
    es.get.side_effect = [Err(503), Err(503), {"_source": {}}]
    assert get_retrying_recovery(es, delay=0, index="i", id="1") == {"_source": {}}
    assert es.get.call_count == 3
    es.get.reset_mock()
    es.get.side_effect = Err(500)
    with pytest.raises(Err):
        get_retrying_recovery(es, delay=0, index="i", id="1")
    assert es.get.call_count == 1
