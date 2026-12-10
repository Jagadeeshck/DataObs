"""
Tests for ElasticsearchMLManager.

Uses fake ML/ES clients — no real Elasticsearch needed.
The mocks accept the elasticsearch-py 8.x keyword-argument API
(body= is removed; all params passed as keyword args).
"""

import pytest

from src.analytics.elasticsearch_ml import ElasticsearchMLManager, MLJobConfig

# ---------------------------------------------------------------------------
# Fake ML sub-client (mirrors es.ml.*)
# ---------------------------------------------------------------------------


class _MLApi:
    def __init__(self):
        self.calls: list = []
        self.scope = {"tenant_id": "t1", "environment": "prod", "monitor_id": "m1"}

    def put_job(self, job_id, **kwargs):  # was: put_job(self, job_id, body)
        self.calls.append(("put_job", job_id, kwargs))

    def put_datafeed(self, datafeed_id, **kwargs):  # was: put_datafeed(self, datafeed_id, body)
        self.calls.append(("put_datafeed", datafeed_id, kwargs))

    def get_jobs(self, job_id):
        return {"jobs": [{"job_id": job_id, "custom_settings": {"dataobs": dict(self.scope)}}]}

    def update_datafeed(self, datafeed_id, **kwargs):
        self.calls.append(("update_datafeed", datafeed_id, kwargs))

    def stop_datafeed(self, datafeed_id, force=False):
        self.calls.append(("stop_datafeed", datafeed_id))

    def open_job(self, job_id):
        self.calls.append(("open_job", job_id))

    def start_datafeed(self, datafeed_id, start):
        self.calls.append(("start_datafeed", datafeed_id, start))
        return {"started": True}


# ---------------------------------------------------------------------------
# Fake ES client (mirrors es.search with keyword-arg API)
# ---------------------------------------------------------------------------


class _FakeES:
    def __init__(self):
        self.ml = _MLApi()
        self.search_calls: list = []

    def search(self, index, **kwargs):  # was: search(self, index, body)
        self.search_calls.append({"index": index, **kwargs})
        return {"hits": {"hits": []}}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
_SCOPE = {"tenant_id": "t1", "environment": "prod", "monitor_id": "m1"}
_READ = {"tenant_id": "t1", "environment": "prod"}


def test_ensure_job_creates_job_and_datafeed():
    es = _FakeES()
    manager = ElasticsearchMLManager(es)

    manager.ensure_job(
        MLJobConfig(
            job_id="dataobs-freshness-age-anomaly",
            description="freshness",
            index_pattern="dataobs-freshness*",
            **_SCOPE,
        )
    )

    call_names = [c[0] for c in es.ml.calls]
    assert "put_job" in call_names
    assert "put_datafeed" in call_names


def test_ensure_job_passes_correct_job_id():
    es = _FakeES()
    manager = ElasticsearchMLManager(es)

    manager.ensure_job(
        MLJobConfig(
            job_id="my-custom-job",
            description="test",
            index_pattern="dataobs-*",
            **_SCOPE,
        )
    )

    put_job_calls = [(c[1]) for c in es.ml.calls if c[0] == "put_job"]
    assert "my-custom-job" in put_job_calls


def test_get_top_anomalies_searches_ml_index():
    es = _FakeES()
    manager = ElasticsearchMLManager(es)

    manager.get_top_anomalies(job_id="dataobs-freshness-age-anomaly", severity_threshold=70, size=5, **_READ)

    assert len(es.search_calls) == 1
    call = es.search_calls[0]
    assert call["index"] == ".ml-anomalies-*"
    assert call["size"] == 5


def test_get_top_anomalies_applies_severity_filter():
    es = _FakeES()
    manager = ElasticsearchMLManager(es)

    manager.get_top_anomalies(job_id="dataobs-freshness-age-anomaly", severity_threshold=70, size=5, **_READ)

    query_filters = es.search_calls[0]["query"]["bool"]["filter"]
    range_filters = [f for f in query_filters if "range" in f]
    assert any(f["range"].get("record_score", {}).get("gte") == 70 for f in range_filters)


def test_get_top_anomalies_applies_job_id_filter():
    es = _FakeES()
    manager = ElasticsearchMLManager(es)

    manager.get_top_anomalies(job_id="dataobs-freshness-age-anomaly", severity_threshold=50, **_READ)

    query_filters = es.search_calls[0]["query"]["bool"]["filter"]
    term_filters = [f for f in query_filters if "term" in f]
    assert any(f["term"].get("job_id") == "dataobs-freshness-age-anomaly" for f in term_filters)


def _put_datafeed_query(es):
    return [c for c in es.ml.calls if c[0] == "put_datafeed"][0][2]["query"]


def test_datafeed_query_restricts_to_tenant_environment_and_monitor():
    es = _FakeES()
    ElasticsearchMLManager(es).ensure_job(
        MLJobConfig(job_id="j", description="d", index_pattern="dataobs-quality-results-t1", **_SCOPE)
    )
    filters = _put_datafeed_query(es)["bool"]["filter"]
    assert {"exists": {"field": "age_seconds"}} in filters
    assert {"term": {"tenant_id": "t1"}} in filters
    assert {"term": {"environment": "prod"}} in filters
    assert {"term": {"check_id": "m1"}} in filters
    job = [c for c in es.ml.calls if c[0] == "put_job"][0][2]
    assert job["custom_settings"]["dataobs"] == _SCOPE


@pytest.mark.parametrize("missing", ["tenant_id", "environment", "monitor_id"])
def test_ensure_job_refuses_missing_scope(missing):
    es = _FakeES()
    scope = {**_SCOPE, missing: ""}
    with pytest.raises(ValueError):
        ElasticsearchMLManager(es).ensure_job(MLJobConfig(job_id="j", description="d", index_pattern="x", **scope))
    assert es.ml.calls == []


@pytest.mark.parametrize("bad", ["*", "a,b", "t1 OR 1", "../x", "t*"])
def test_ensure_job_refuses_wildcard_or_unsafe_identifiers(bad):
    es = _FakeES()
    with pytest.raises(ValueError):
        ElasticsearchMLManager(es).ensure_job(
            MLJobConfig(job_id="j", description="d", index_pattern="x", **{**_SCOPE, "tenant_id": bad})
        )
    assert es.ml.calls == []


def test_get_top_anomalies_denies_other_tenant_or_environment_or_monitor():
    es = _FakeES()
    mgr = ElasticsearchMLManager(es)
    for kwargs in (
        {"tenant_id": "t2", "environment": "prod"},
        {"tenant_id": "t1", "environment": "dev"},
        {"tenant_id": "t1", "environment": "prod", "monitor_id": "m2"},
    ):
        out = mgr.get_top_anomalies("j", **kwargs)
        assert out["hits"]["hits"] == []
    assert es.search_calls == []  # never queried .ml-anomalies-* for a foreign scope


def test_get_top_anomalies_denies_job_without_recorded_scope():
    es = _FakeES()
    es.ml.scope = {}
    out = ElasticsearchMLManager(es).get_top_anomalies("legacy", **_READ)
    assert out["hits"]["hits"] == [] and es.search_calls == []


def test_get_top_anomalies_requires_scope_arguments():
    with pytest.raises(ValueError):
        ElasticsearchMLManager(_FakeES()).get_top_anomalies("j", tenant_id="", environment="prod")


def test_upgrade_datafeed_scope_replaces_query_for_legacy_job():
    es = _FakeES()
    ElasticsearchMLManager(es).upgrade_datafeed_scope(
        MLJobConfig(job_id="j", description="d", index_pattern="x", **_SCOPE)
    )
    names = [c[0] for c in es.ml.calls]
    assert names == ["stop_datafeed", "update_datafeed", "open_job", "start_datafeed"]
    assert {"term": {"tenant_id": "t1"}} in es.ml.calls[1][2]["query"]["bool"]["filter"]


def test_upgrade_datafeed_scope_refuses_foreign_job():
    es = _FakeES()
    with pytest.raises(PermissionError):
        ElasticsearchMLManager(es).upgrade_datafeed_scope(
            MLJobConfig(job_id="j", description="d", index_pattern="x", **{**_SCOPE, "tenant_id": "t2"})
        )
    assert es.ml.calls == []


def test_default_shared_jobs_removed():
    import src.analytics.elasticsearch_ml as mod

    assert not hasattr(mod, "DEFAULT_DATAOBS_ML_JOBS")
