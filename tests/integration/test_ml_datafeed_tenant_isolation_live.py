"""Live proof that per-monitor ML datafeeds and anomaly reads are tenant/monitor isolated.

Opt-in: requires an ML-capable Elasticsearch (trial/Platinum/Enterprise licence). Security may be
disabled on the test cluster. Run with::

    RUN_ML_DATAFEED_ISOLATION=1 DATAOBS_ML_ES_URL=http://localhost:9200 \
        RUN_INTEGRATION_TESTS=1 pytest tests/integration/test_ml_datafeed_tenant_isolation_live.py -s

The CI workflow that should run this is the Elasticsearch 9.5.7 trial-licence integration job
(``docker-compose.certification.yml`` with ``xpack.license.self_generated.type=trial``).
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_ML_DATAFEED_ISOLATION") != "1" or not os.getenv("DATAOBS_ML_ES_URL"),
    reason="requires an ML-licensed Elasticsearch (set RUN_ML_DATAFEED_ISOLATION=1 and DATAOBS_ML_ES_URL)",
)


class _Type(str, Enum):
    METRIC = "metric"
    FRESHNESS = "freshness"


@dataclass
class _Monitor:
    id: str
    tenant_id: str
    environment: str
    monitor_type: _Type


def _preview(es, datafeed_id):
    return es.ml.preview_datafeed(datafeed_id=datafeed_id).body


def test_datafeed_preview_returns_only_own_tenant_and_monitor_documents():
    from elasticsearch import Elasticsearch

    from services.monitoring.ml_detector_registry import MLDetectorRegistry
    from src.analytics.elasticsearch_ml import ElasticsearchMLManager
    from src.api.es_store import ElasticsearchStore
    from src.quality.freshness import FreshnessResult

    es = Elasticsearch(os.environ["DATAOBS_ML_ES_URL"])
    suffix = uuid.uuid4().hex[:6]
    tenants = {"alpha": f"ta{suffix}", "beta": f"tb{suffix}"}
    env = "prod"
    now = datetime.now(timezone.utc)
    # (tenant, monitor) -> distinct metric base so a preview row is attributable to its source.
    metric_monitors = {("alpha", "mon-a1"): 1000.0, ("alpha", "mon-a2"): 2000.0, ("beta", "mon-b1"): 3000.0}

    # Quality results written through the real store (per-tenant index + strict keyword mapping).
    for (tenant, monitor), base in metric_monitors.items():
        store = ElasticsearchStore(es, tenant_id=tenants[tenant])
        for i in range(5):
            store.save_quality_result(
                {
                    "environment": env,
                    "check_id": monitor,
                    "check_name": monitor,
                    "check_type": "metric",
                    "dataset": f"ds-{tenant}-{monitor}",
                    "severity": "high",
                    "status": "PASS",
                    "table": "t",
                    "score": 1.0,
                    "metric_value": base + i,
                    "@timestamp": (now - timedelta(minutes=10 * (i + 1))).isoformat(),
                }
            )

    # Freshness results through the real result serializer into the shared freshness index.
    fresh_index = f"dataobs-freshness-{suffix}"
    es.indices.create(
        index=fresh_index,
        mappings={
            "properties": {
                "@timestamp": {"type": "date"},
                "tenant_id": {"type": "keyword"},
                "environment": {"type": "keyword"},
                "check_id": {"type": "keyword"},
                "dataset": {"type": "keyword"},
                "severity": {"type": "keyword"},
                "check_type": {"type": "keyword"},
                "age_seconds": {"type": "double"},
            }
        },
    )
    fresh_monitors = {("alpha", "fr-a"): 100.0, ("beta", "fr-b"): 9000.0}
    for (tenant, monitor), base in fresh_monitors.items():
        for i in range(5):
            doc = FreshnessResult(
                dataset_name=f"ds-{tenant}-{monitor}",
                checked_at=now - timedelta(minutes=10 * (i + 1)),
                last_updated_at=None,
                age_seconds=base + i,
                is_stale=False,
                severity="high",
                max_age_seconds=3600.0,
                tenant_id=tenants[tenant],
                environment=env,
                monitor_id=monitor,
            ).to_es_doc()
            es.index(index=fresh_index, document=doc)
    es.indices.refresh(index="dataobs-quality-results-*," + fresh_index)

    class _FreshnessManager(ElasticsearchMLManager):
        """Point the shared freshness pattern at this test's uniquely named index only."""

        def ensure_job(self, config):
            if config.index_pattern == "dataobs-freshness*":
                config.index_pattern = fresh_index
            super().ensure_job(config)

    registry = MLDetectorRegistry(es, ml_manager=_FreshnessManager(es))
    monitors = [_Monitor(m, tenants[t], env, _Type.METRIC) for (t, m) in metric_monitors] + [
        _Monitor(m, tenants[t], env, _Type.FRESHNESS) for (t, m) in fresh_monitors
    ]
    proof: dict = {}
    try:
        for monitor in monitors:
            record = registry.register(monitor)
            assert record.provisioning_state == "active", record.last_error_code
            rows = _preview(es, record.datafeed_id)
            datasets = {r["dataset"] for r in rows}
            tenant_name = next(k for k, v in tenants.items() if v == monitor.tenant_id)
            assert datasets == {f"ds-{tenant_name}-{monitor.id}"}, (monitor.id, datasets)
            assert len(rows) == 5
            proof[record.ml_job_id] = {"rows": len(rows), "datasets": sorted(datasets)}

        # Cross-tenant read: another tenant naming alpha's job id gets nothing and no search is run.
        alpha_job = registry.get(tenants["alpha"], env, "mon-a1")["ml_job_id"]
        manager = ElasticsearchMLManager(es)
        es.index(
            index=".ml-anomalies-custom-dataobs-iso-test",
            document={"job_id": alpha_job, "result_type": "record", "record_score": 99.0, "timestamp": 1},
            refresh=True,
        )
        own = manager.get_top_anomalies(alpha_job, tenant_id=tenants["alpha"], environment=env, monitor_id="mon-a1")
        foreign_tenant = manager.get_top_anomalies(alpha_job, tenant_id=tenants["beta"], environment=env)
        foreign_monitor = manager.get_top_anomalies(
            alpha_job, tenant_id=tenants["alpha"], environment=env, monitor_id="mon-a2"
        )
        proof["read_own_hits"] = len(own["hits"]["hits"])
        proof["read_foreign_tenant_hits"] = len(foreign_tenant["hits"]["hits"])
        proof["read_foreign_monitor_hits"] = len(foreign_monitor["hits"]["hits"])
        assert proof["read_own_hits"] == 1
        assert proof["read_foreign_tenant_hits"] == 0
        assert proof["read_foreign_monitor_hits"] == 0
        print("ML_DATAFEED_ISOLATION_PROOF " + json.dumps(proof, sort_keys=True))
    finally:
        for monitor in monitors:
            registry.deregister(monitor.tenant_id, monitor.environment, monitor.id)
        es.indices.delete(index=fresh_index, ignore_unavailable=True)
        es.indices.delete(index=".ml-anomalies-custom-dataobs-iso-test", ignore_unavailable=True)
        for tenant in tenants.values():
            es.indices.delete(index=f"dataobs-quality-results-{tenant}", ignore_unavailable=True)


def test_legacy_unscoped_datafeed_leaks_and_upgrade_scopes_it():
    """Negative control: the pre-fix datafeed query returns every tenant's rows; the upgrade fixes it."""
    from elasticsearch import Elasticsearch

    from src.analytics.elasticsearch_ml import ElasticsearchMLManager, MLJobConfig

    es = Elasticsearch(os.environ["DATAOBS_ML_ES_URL"])
    suffix = uuid.uuid4().hex[:6]
    index = f"dataobs-quality-results-legacy{suffix}"
    es.indices.create(
        index=index,
        mappings={
            "properties": {
                "@timestamp": {"type": "date"},
                "tenant_id": {"type": "keyword"},
                "environment": {"type": "keyword"},
                "check_id": {"type": "keyword"},
                "dataset": {"type": "keyword"},
                "metric_value": {"type": "double"},
            }
        },
    )
    now = datetime.now(timezone.utc)
    for tenant in ("lt1", "lt2"):
        for i in range(3):
            es.index(
                index=index,
                document={
                    "@timestamp": (now - timedelta(minutes=10 * (i + 1))).isoformat(),
                    "tenant_id": tenant,
                    "environment": "prod",
                    "check_id": "m1",
                    "dataset": f"ds-{tenant}",
                    "metric_value": float(i),
                },
            )
    es.indices.refresh(index=index)
    job_id = f"dataobs-legacy-{suffix}"
    datafeed_id = f"datafeed-{job_id}"
    try:
        es.ml.put_job(
            job_id=job_id,
            analysis_config={"bucket_span": "15m", "detectors": [{"function": "mean", "field_name": "metric_value"}]},
            data_description={"time_field": "@timestamp"},
        )
        es.ml.put_datafeed(
            datafeed_id=datafeed_id,
            job_id=job_id,
            indices=[index],
            query={"bool": {"filter": [{"exists": {"field": "metric_value"}}]}},  # pre-fix query
        )
        legacy_rows = _preview(es, datafeed_id)
        assert len(legacy_rows) == 6  # both tenants leak into the one job
        config = MLJobConfig(
            job_id=job_id,
            description="legacy",
            index_pattern=index,
            detector_field="metric_value",
            tenant_id="lt1",
            environment="prod",
            monitor_id="m1",
        )
        ElasticsearchMLManager(es).upgrade_datafeed_scope(config)  # documented upgrade path
        scoped_rows = _preview(es, datafeed_id)
        print("ML_LEGACY_LEAK_ROWS", len(legacy_rows), "SCOPED_ROWS", len(scoped_rows))
        assert len(scoped_rows) == 3
    finally:
        ElasticsearchMLManager(es).delete_job(job_id)
        es.indices.delete(index=index, ignore_unavailable=True)
