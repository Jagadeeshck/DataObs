from __future__ import annotations

from dataclasses import fields
from typing import Any

from elasticsearch import Elasticsearch, NotFoundError

from src.security.tenant_context import IDENTIFIER

from .models import LineageEdge

# The indices OpenLineage ingest writes (see src/data_observability/store_extensions.py).
DATASET_EDGES_PREFIX = "dataobs-lineage-edges-v1-"  # one index per tenant
COLUMN_EDGES = "dataobs-column-lineage-edges-v1"  # shared by all tenants; the tenant_id filter isolates them
JOB_RUNS_PREFIX = "dataobs-job-runs-v1-"  # one index per tenant
OPENLINEAGE_DECLARED = "produces"  # written by src/data_observability/service.py for dataset edges
RELATIONSHIP_TYPES = frozenset({"direct", "correlated", "inferred", "unknown"})


class ElasticsearchLineageRepository:
    """Bounded ES 9.x repository using scoped, frontier-based adjacency queries."""

    edge_warnings = ("edge staleness is not evaluated; stale=false does not mean the evidence is fresh",)

    def __init__(self, client: Elasticsearch) -> None:
        self.client = client

    @staticmethod
    def _scope(tenant_id: str, environment: str) -> list[dict[str, Any]]:
        return [{"term": {"tenant_id": tenant_id}}, {"term": {"environment": environment}}]

    @staticmethod
    def _edge_scope(tenant_id: str, environment: str) -> list[dict[str, Any]]:
        # Ingest leaves `environment` to dynamic mapping, so only the keyword subfield matches exactly.
        return [{"term": {"tenant_id": tenant_id}}, {"term": {"environment.keyword": environment}}]

    @staticmethod
    def _tenant_index(prefix: str, tenant_id: str) -> str:
        if not isinstance(tenant_id, str) or not IDENTIFIER.fullmatch(tenant_id):
            raise ValueError("tenant ID is not a valid single-index identifier")
        return f"{prefix}{tenant_id}"

    @staticmethod
    def _edge(source: dict[str, Any], *, column: bool) -> LineageEdge:
        allowed = {item.name for item in fields(LineageEdge)}
        values = {key: value for key, value in source.items() if key in allowed}
        values["evidence_refs"] = tuple(values.get("evidence_refs", ()))
        values["level"] = "column" if column else "dataset"
        declared = values.get("relationship_type")
        if declared == OPENLINEAGE_DECLARED or (column and declared is None):
            declared = "direct"  # OpenLineage ingest is the only writer of these edges; they are declared, not inferred
        values["relationship_type"] = declared if declared in RELATIONSHIP_TYPES else "unknown"
        return LineageEdge(**values)

    def _search_edges(self, tenant_id: str, *, column: bool, **search: Any) -> list[LineageEdge]:
        try:
            tenant_index = self._tenant_index(DATASET_EDGES_PREFIX, tenant_id)  # validates the tenant ID on both paths
            index = COLUMN_EDGES if column else tenant_index
            result = self.client.search(index=index, **search)
        except NotFoundError:
            return []  # the index is created by the first ingest that writes an edge
        return [self._edge(hit["_source"], column=column) for hit in result["hits"]["hits"]]

    def get_asset_node(self, tenant_id: str, environment: str, asset_id: str) -> dict | None:
        result = self.client.search(
            index="dataobs-assets-v1-read",
            size=1,
            query={"bool": {"filter": [*self._scope(tenant_id, environment), {"term": {"asset_id": asset_id}}]}},
        )
        hits = result["hits"]["hits"]
        return dict(hits[0]["_source"]) if hits else None

    def get_edge(self, tenant_id: str, environment: str, edge_id: str) -> LineageEdge | None:
        for column in (False, True):
            edges = self._search_edges(
                tenant_id,
                column=column,
                size=1,
                query={"bool": {"filter": [*self._edge_scope(tenant_id, environment), {"term": {"edge_id": edge_id}}]}},
            )
            if edges:
                return edges[0]
        return None

    def list_adjacent_edges(
        self,
        tenant_id: str,
        environment: str,
        node_ids: tuple[str, ...],
        direction: str,
        *,
        column: bool = False,
        include_stale: bool = False,
        as_of: str | None = None,
        limit: int = 500,
    ) -> list[LineageEdge]:
        if not node_ids or len(node_ids) > 1000 or not 1 <= limit <= 2500:
            raise ValueError("adjacency query exceeds a safety bound")
        should = []
        if direction in {"downstream", "both"}:
            should.append({"terms": {"source_asset_id": list(node_ids)}})
        if direction in {"upstream", "both"}:
            should.append({"terms": {"target_asset_id": list(node_ids)}})
        filters: list[dict[str, Any]] = [
            *self._edge_scope(tenant_id, environment),
            {"term": {"active": True}},
            {"bool": {"should": should, "minimum_should_match": 1}},
        ]
        if as_of:
            filters.append({"range": {"observed_at": {"lte": as_of}}})
        return self._search_edges(
            tenant_id,
            column=column,
            size=limit,
            timeout="5s",
            query={"bool": {"filter": filters}},
            sort=["source_asset_id", "target_asset_id", "edge_id"],
        )

    def _edges_by(
        self, tenant_id: str, environment: str, field: str, values: list[str], limit: int
    ) -> list[LineageEdge]:
        return self._search_edges(
            tenant_id,
            column=False,
            size=min(limit, 500),
            query={"bool": {"filter": [*self._edge_scope(tenant_id, environment), {"terms": {field: values}}]}},
            sort=["edge_id"],
        )

    def _run_ids(self, tenant_id: str, environment: str, source_run_id: str) -> list[str]:
        """Edges carry the canonical run ID; resolve the producer's run.runId to it."""
        try:
            result = self.client.search(
                index=self._tenant_index(JOB_RUNS_PREFIX, tenant_id),
                size=100,
                query={
                    "bool": {
                        "filter": [
                            *self._edge_scope(tenant_id, environment),
                            {"term": {"source_run_id.keyword": source_run_id}},
                        ]
                    }
                },
            )
        except NotFoundError:
            return []
        return [hit["_source"]["job_run_id"] for hit in result["hits"]["hits"]]

    def list_edges_by_job(self, tenant_id: str, environment: str, job_id: str, limit: int = 500) -> list[LineageEdge]:
        return self._edges_by(tenant_id, environment, "job_id", [job_id], limit)

    def list_edges_by_run(self, tenant_id: str, environment: str, run_id: str, limit: int = 500) -> list[LineageEdge]:
        run_ids = [run_id, *self._run_ids(tenant_id, environment, run_id)]
        return self._edges_by(tenant_id, environment, "job_run_id", run_ids, limit)

    def append_schema_change(self, tenant_id: str, environment: str, change: dict) -> None:
        doc = {**change, "tenant_id": tenant_id, "environment": environment}
        self.client.create(index="logs-dataobs.lineage-change-default", id=change["change_id"], document=doc)

    def list_schema_changes(self, tenant_id: str, environment: str, limit: int = 100) -> list[dict]:
        result = self.client.search(
            index="logs-dataobs.lineage-change-*",
            size=min(limit, 100),
            query={"bool": {"filter": self._scope(tenant_id, environment)}},
            sort=[{"observed_at": "desc"}, {"change_id": "asc"}],
        )
        return [dict(hit["_source"]) for hit in result["hits"]["hits"]]

    def append_impact_evaluation(self, tenant_id: str, environment: str, evaluation: dict) -> None:
        self.client.create(
            index="logs-dataobs.lineage-impact-evaluation-default",
            id=evaluation["analysis_id"],
            document={
                **evaluation,
                "@timestamp": evaluation["evaluated_at"],  # required by the data stream
                # `paths` is mapped `flattened`, which takes objects only, not arrays of strings.
                "paths": [{"asset_ids": list(path)} for path in evaluation["paths"]],
                "tenant_id": tenant_id,
                "environment": environment,
            },
        )

    def get_impact_evaluation(self, tenant_id: str, environment: str, analysis_id: str) -> dict | None:
        result = self.client.search(
            index="logs-dataobs.lineage-impact-evaluation-*",
            size=1,
            query={"bool": {"filter": [*self._scope(tenant_id, environment), {"term": {"analysis_id": analysis_id}}]}},
        )
        hits = result["hits"]["hits"]
        if not hits:
            return None
        evaluation = dict(hits[0]["_source"])
        evaluation.pop("@timestamp", None)
        evaluation["paths"] = [path["asset_ids"] for path in evaluation.get("paths", [])]
        return evaluation
