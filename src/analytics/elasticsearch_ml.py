"""Elasticsearch ML helpers for DataObs anomaly detection use cases."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict

if TYPE_CHECKING:
    from elasticsearch import Elasticsearch
else:
    Elasticsearch = Any


@dataclass
class MLJobConfig:
    job_id: str
    description: str
    index_pattern: str
    time_field: str = "@timestamp"
    bucket_span: str = "15m"
    detector_function: str = "high_mean"
    detector_field: str = "age_seconds"
    query_delay: str = "90s"
    # Mandatory isolation scope. A job without all three is refused (fail closed).
    tenant_id: str = ""
    environment: str = ""
    monitor_id: str = ""
    # Field names written by the result writers. Quality results (src/quality/runner.py +
    # src/api/es_store.py) and freshness results (src/quality/freshness.py) both write
    # tenant_id, environment and check_id (== monitor id).
    tenant_field: str = "tenant_id"
    environment_field: str = "environment"
    monitor_field: str = "check_id"


SCOPE_SETTINGS_KEY = "dataobs"
# Identifiers are interpolated into index patterns and job ids: no wildcards, commas or spaces.
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def validate_scope(tenant_id: str, environment: str, monitor_id: str) -> None:
    """Raise ValueError unless every scope component is a present, wildcard-free identifier."""
    for name, value in (("tenant_id", tenant_id), ("environment", environment), ("monitor_id", monitor_id)):
        if not value or not _SAFE_ID.match(value):
            raise ValueError(f"ML job scope requires a valid {name}")


def build_datafeed_query(config: MLJobConfig) -> Dict[str, Any]:
    """Datafeed query restricted to the job's own tenant, environment and monitor."""
    validate_scope(config.tenant_id, config.environment, config.monitor_id)
    return {
        "bool": {
            "filter": [
                {"exists": {"field": config.detector_field}},
                {"term": {config.tenant_field: config.tenant_id}},
                {"term": {config.environment_field: config.environment}},
                {"term": {config.monitor_field: config.monitor_id}},
            ]
        }
    }


def job_scope_settings(config: MLJobConfig) -> Dict[str, Any]:
    return {
        SCOPE_SETTINGS_KEY: {
            "tenant_id": config.tenant_id,
            "environment": config.environment,
            "monitor_id": config.monitor_id,
        }
    }


class ElasticsearchMLManager:
    """Manages native Elasticsearch ML jobs for DataObs signals."""

    def __init__(self, es_client: Elasticsearch):
        self.es = es_client

    def ensure_job(self, config: MLJobConfig) -> None:
        """Create an anomaly detection job + datafeed restricted to one tenant/environment/monitor."""
        query = build_datafeed_query(config)  # validates scope before any ES call

        job_body: Dict[str, Any] = {
            "description": config.description,
            "analysis_config": {
                "bucket_span": config.bucket_span,
                "detectors": [
                    {
                        "function": config.detector_function,
                        "field_name": config.detector_field,
                    }
                ],
                "influencers": ["dataset", "severity", "check_type"],
            },
            "data_description": {"time_field": config.time_field},
            "custom_settings": job_scope_settings(config),
        }
        self.es.ml.put_job(job_id=config.job_id, **job_body)

        datafeed_id = f"datafeed-{config.job_id}"
        datafeed_body = {
            "job_id": config.job_id,
            "indices": [config.index_pattern],
            "query_delay": config.query_delay,
            "query": query,
        }
        self.es.ml.put_datafeed(datafeed_id=datafeed_id, **datafeed_body)

    def start_job(self, job_id: str, start: str = "now-30d") -> Dict[str, Any]:
        datafeed_id = f"datafeed-{job_id}"
        self.es.ml.open_job(job_id=job_id)
        return self.es.ml.start_datafeed(datafeed_id=datafeed_id, start=start)

    def job_scope(self, job_id: str) -> Dict[str, Any]:
        """Return the tenant/environment/monitor scope recorded on a job, or {} if unknown."""
        try:
            resp = self.es.ml.get_jobs(job_id=job_id)
            jobs = resp.get("jobs", [])
            if len(jobs) != 1:
                return {}
            scope = (jobs[0].get("custom_settings") or {}).get(SCOPE_SETTINGS_KEY) or {}
            return dict(scope)
        except Exception:
            return {}

    def upgrade_datafeed_scope(self, config: MLJobConfig) -> Dict[str, Any]:
        """Re-scope the datafeed of an existing job created before tenant filtering existed.

        Additive upgrade path: stops the datafeed, replaces its query with the scoped query,
        then restarts it. Refuses jobs whose recorded scope differs from ``config``.
        """
        query = build_datafeed_query(config)
        recorded = self.job_scope(config.job_id)
        if recorded and recorded != job_scope_settings(config)[SCOPE_SETTINGS_KEY]:
            raise PermissionError("job scope does not match requested tenant/environment/monitor")
        datafeed_id = f"datafeed-{config.job_id}"
        try:
            self.es.ml.stop_datafeed(datafeed_id=datafeed_id, force=True)
        except Exception:
            pass
        self.es.ml.update_datafeed(datafeed_id=datafeed_id, query=query)
        try:
            self.es.ml.open_job(job_id=config.job_id)
        except Exception:
            pass  # already open
        return self.es.ml.start_datafeed(datafeed_id=datafeed_id, start="now-30d")

    def get_top_anomalies(
        self,
        job_id: str,
        severity_threshold: int = 50,
        size: int = 20,
        *,
        tenant_id: str,
        environment: str,
        monitor_id: str | None = None,
    ) -> Dict[str, Any]:
        """Return anomaly records above a score threshold for a job the caller owns.

        The job must carry a recorded scope equal to the requesting tenant/environment (and
        monitor when given); otherwise an empty result is returned so one tenant can never
        read another tenant's anomalies by naming its job id.
        """
        empty: Dict[str, Any] = {"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}}
        if not tenant_id or not environment:
            raise ValueError("tenant_id and environment are required to read anomaly records")
        scope = self.job_scope(job_id)
        if scope.get("tenant_id") != tenant_id or scope.get("environment") != environment:
            return empty
        if monitor_id is not None and scope.get("monitor_id") != monitor_id:
            return empty
        return self.es.search(
            index=".ml-anomalies-*",
            size=size,
            sort=[{"record_score": "desc"}],
            query={
                "bool": {
                    "filter": [
                        {"term": {"job_id": job_id}},
                        {"term": {"result_type": "record"}},
                        {"range": {"record_score": {"gte": severity_threshold}}},
                    ]
                }
            },
        )

    def stop_job(self, job_id: str) -> None:
        """Stop the datafeed and close the job. Idempotent and tolerant."""

        datafeed_id = f"datafeed-{job_id}"
        try:
            self.es.ml.stop_datafeed(datafeed_id=datafeed_id, force=True)
        except Exception:
            # Datafeed may already be stopped or absent; closing the job is what matters.
            pass
        self.es.ml.close_job(job_id=job_id, force=True)

    def delete_job(self, job_id: str) -> None:
        """Fully remove a job and its datafeed. Used on monitor delete/disable.

        Stops the datafeed first (required before deletion), then deletes the
        datafeed and the job. Tolerant of partially-created resources so that
        monitor teardown never fails on an already-absent job.
        """

        datafeed_id = f"datafeed-{job_id}"
        try:
            self.es.ml.stop_datafeed(datafeed_id=datafeed_id, force=True)
        except Exception:
            pass
        try:
            self.es.ml.delete_datafeed(datafeed_id=datafeed_id, force=True)
        except Exception:
            pass
        self.es.ml.delete_job(job_id=job_id, force=True)


# NOTE: the former DEFAULT_DATAOBS_ML_JOBS (shared "dataobs-freshness-age-anomaly" and
# "dataobs-quality-rowcount-anomaly" jobs) were removed. They read every tenant's documents
# into one model and nothing in the codebase referenced them. Per-monitor jobs are provisioned
# only through MLDetectorRegistry, always scoped to one tenant/environment/monitor.
