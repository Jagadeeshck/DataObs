import threading
from unittest.mock import MagicMock

import pytest
from elasticsearch import BadRequestError

from packages.elastic_store.idempotent_create import create_index_idempotent

MAPPING = {"dynamic": "strict", "properties": {"a": {"type": "keyword"}, "o": {"properties": {"b": {"type": "date"}}}}}


def _err(kind="resource_already_exists_exception"):
    return BadRequestError("boom", meta=MagicMock(status=400), body={"error": {"type": kind}})


def _es(live_mapping=None, exc=None):
    es = MagicMock()
    es.indices.create.side_effect = exc if exc is not None else _err()
    es.indices.get.return_value = {"idx": {"mappings": live_mapping if live_mapping is not None else MAPPING}}
    return es


def test_already_exists_matching_succeeds_once():
    es = _es()
    assert create_index_idempotent(es, "idx", mappings=MAPPING) is False
    es.indices.create.assert_called_once()


def test_already_exists_type_mismatch_raises():
    live = {"dynamic": "strict", "properties": {"a": {"type": "text"}, "o": {"properties": {"b": {"type": "date"}}}}}
    with pytest.raises(RuntimeError, match="idx.*a"):
        create_index_idempotent(_es(live), "idx", mappings=MAPPING)


def test_already_exists_dynamic_mismatch_raises():
    live = {**MAPPING, "dynamic": "false"}
    with pytest.raises(RuntimeError, match="dynamic"):
        create_index_idempotent(_es(live), "idx", mappings=MAPPING)


def test_extra_live_fields_ok():
    live = {**MAPPING, "properties": {**MAPPING["properties"], "extra": {"type": "keyword"}}}
    assert create_index_idempotent(_es(live), "idx", mappings=MAPPING) is False


def test_other_400_reraises():
    with pytest.raises(BadRequestError):
        create_index_idempotent(_es(exc=_err("mapper_parsing_exception")), "idx", mappings=MAPPING)


def test_non_api_error_reraises():
    with pytest.raises(ValueError):
        create_index_idempotent(_es(exc=ValueError("x")), "idx", mappings=MAPPING)


def test_concurrent_creates_both_succeed():
    lock = threading.Lock()
    created = []

    def create(**kw):
        with lock:
            if created:
                raise _err()
            created.append(kw["index"])

    es = MagicMock()
    es.indices.create.side_effect = create
    es.indices.get.return_value = {"idx": {"mappings": MAPPING}}
    barrier = threading.Barrier(2)
    results, errors = [], []

    def run():
        barrier.wait()
        try:
            results.append(create_index_idempotent(es, "idx", mappings=MAPPING))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert sorted(results) == [False, True]
