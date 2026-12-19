"""Cross-tenant OpenLineage isolation reproduction (harness-only, not a product test).

Runs the DataObs API in-process (FastAPI TestClient) against ONE local Elasticsearch. Two principals are
injected through the authenticator: each is authorised for exactly one tenant (A or B), so the request
tenant is resolved server-side from the principal, as in production. The deployment tenant stays "default".

Flow: A ingests OpenLineage; B reads assets, columns, job runs, lineage edges, column edges and the lineage
graph and the script counts tenant-A documents visible to B; then B ingests the same dataset name and
eventId with different content, a third tenant C ingests A's identical event, and the dedup/409/overwrite
outcome is recorded. Lineage responses echo the requested asset id in their envelope; only nested results
are counted for those endpoints.

Use a FRESH Elasticsearch (the event id is durable, so a second run against the same data is deduplicated).

Usage:
    ES_URL=http://127.0.0.1:19200 python scripts/demo/openlineage_cross_tenant_repro.py
Exit code 0 when no tenant-A document is visible to B and B's ingest is neither deduplicated nor
rejected; 1 when any leak, dedup/409 or errored read is observed (the expected result BEFORE the fix); 2 on
setup errors.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any

ES_URL = os.environ.get("ES_URL", "http://127.0.0.1:19200")
os.environ.update(
    {
        "DATAOBS_ENV": "development",
        "DATAOBS_STORE_BACKEND": "elasticsearch",
        "DATAOBS_TENANT_ID": "default",  # deployment tenant
        "ELASTICSEARCH_URL": ES_URL,
        "ELASTICSEARCH_USER": "",
        "ELASTICSEARCH_PASSWORD": "",
        "ELASTICSEARCH_VERIFY_TLS": "false",
    }
)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from elasticsearch import Elasticsearch  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.api.app import create_app  # noqa: E402
from src.security.models import Principal, TenantAccess  # noqa: E402
from src.security.roles import permissions_for_roles  # noqa: E402

TENANT_A, TENANT_B, TENANT_C, ENVIRONMENT = "tenant-a", "tenant-b", "tenant-c", "development"
MARK = "tenant_a"  # every tenant-A-only identifier contains this marker
EVENT_ID = "repro-shared-event-0001"
SHARED_DATASET = ("warehouse", "shared.orders")
A_IN, A_OUT = ("warehouse", f"{MARK}.raw_orders"), ("warehouse", f"{MARK}.orders_out")
COLUMN = f"{MARK}_secret_col"


class _TokenAuthenticator:
    """Maps a bearer token to a principal authorised for exactly one tenant."""

    def authenticate(self, token: str | None) -> Principal:
        tenant = {"token-a": TENANT_A, "token-b": TENANT_B, "token-c": TENANT_C}.get(token or "")
        if tenant is None:
            from src.security.errors import SecurityError

            raise SecurityError("token_missing", "Valid authentication is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            f"user-{tenant}",
            "repro:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(tenant, frozenset({ENVIRONMENT}))}),
        )


def _dataset(ref: tuple[str, str], column: str | None = None, source: tuple[str, str] | None = None) -> dict[str, Any]:
    facets: dict[str, Any] = {"schema": {"fields": [{"name": column or "id", "type": "string"}]}}
    if source and column:
        facets["columnLineage"] = {
            "fields": {
                column: {
                    "inputFields": [
                        {
                            "namespace": source[0],
                            "name": source[1],
                            "field": column,
                            "transformations": [{"type": "DIRECT", "subtype": "IDENTITY", "masking": False}],
                        }
                    ]
                }
            }
        }
    return {"namespace": ref[0], "name": ref[1], "facets": facets}


def _event(job: str, run: str, inputs: list[dict], outputs: list[dict]) -> dict[str, Any]:
    return {
        "eventId": EVENT_ID,
        "eventType": "COMPLETE",
        "eventTime": "2026-07-08T00:05:00Z",
        "producer": "https://dataobs.example/openlineage/cross-tenant-repro",
        "run": {"runId": run},
        "job": {"namespace": "dbt", "name": job},
        "inputs": inputs,
        "outputs": outputs,
    }


def _headers(tenant: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer token-{tenant[-1]}",
        "X-DataObs-Tenant": tenant,
        "X-DataObs-Environment": ENVIRONMENT,
    }


def _count_marked(node: Any) -> int:
    """Count JSON objects that carry a tenant-A marker in any of their own string/list-of-string values."""
    if isinstance(node, dict):
        own = any(
            (isinstance(v, str) and MARK in v)
            or (isinstance(v, list) and any(isinstance(i, str) and MARK in i for i in v))
            for v in node.values()
        )
        return int(own) + sum(_count_marked(v) for v in node.values())
    if isinstance(node, list):
        return sum(_count_marked(v) for v in node)
    return 0


def _count_marked_excluding_echo(body: Any) -> int:
    """Like _count_marked, but ignore the top-level envelope's own fields, which echo the id B asked for."""
    if isinstance(body, dict):
        return sum(_count_marked(v) for v in body.values())
    return _count_marked(body)


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe=":/.")


def main() -> int:
    es = Elasticsearch(ES_URL, verify_certs=False, request_timeout=30)
    try:
        version = es.info()["version"]["number"]
    except Exception as exc:  # setup error, not a result
        print(f"setup error: Elasticsearch unreachable at {ES_URL}: {exc}", file=sys.stderr)
        return 2
    app = create_app()
    app.state.authenticator = _TokenAuthenticator()
    # Server errors become HTTP 500 responses (counted as 0 visible docs and printed) instead of aborting the run.
    client = TestClient(app, raise_server_exceptions=False)
    out_id, in_id = f"{A_OUT[0]}:{A_OUT[1]}", f"{A_IN[0]}:{A_IN[1]}"
    print(f"elasticsearch={version} api=in-process deployment_tenant=default tenants={TENANT_A},{TENANT_B}")

    # 1. Tenant A ingests (tenant-A-only datasets plus the shared dataset name, with a column lineage edge).
    a_event = _event(
        f"{MARK}_job",
        f"{MARK}-run-1",
        [_dataset(A_IN, COLUMN), _dataset(SHARED_DATASET, COLUMN)],
        [_dataset(A_OUT, COLUMN, A_IN)],
    )
    r = client.post("/api/v1/openlineage/events", json=a_event, headers=_headers(TENANT_A))
    print(f"A ingest: HTTP {r.status_code} {json.dumps(r.json())[:160]}")
    if r.status_code >= 300:
        return 2
    es.indices.refresh(index="*dataobs*,logs-dataobs*", ignore_unavailable=True, allow_no_indices=True)

    # 2. Tenant B reads; count tenant-A documents visible to B.
    def get(path: str) -> Any:
        resp = client.get(path, headers=_headers(TENANT_B))
        return resp.status_code, (
            resp.json() if resp.headers.get("content-type", "").startswith("application/json") else None
        )

    # (path, echoes_requested_id): lineage responses wrap results in an envelope that repeats the requested
    # asset id/column, which B itself supplied; only the nested results can carry tenant-A data.
    reads = {
        "assets (list)": ("/api/data-observability/assets?limit=1000", False),
        "assets (get A output by id)": (f"/api/data-observability/assets/{_quote(out_id)}", False),
        "job runs": ("/api/data-observability/job-runs?limit=1000", False),
        "lineage edges": (f"/api/data-observability/assets/{_quote(out_id)}/lineage", True),
        "column edges": (f"/api/v1/lineage/{_quote(out_id)}/columns/{COLUMN}/upstream", True),
        "lineage graph (upstream)": (f"/api/v1/lineage/{_quote(out_id)}/upstream", True),
        "lineage graph (downstream of A input)": (f"/api/v1/lineage/{_quote(in_id)}/downstream", True),
    }
    counts: dict[str, int] = {}
    print("\nTenant B reads (count of tenant-A documents in the response):")
    errored = False
    for label, (path, echoes) in reads.items():
        status, body = get(path)
        counter = _count_marked_excluding_echo if echoes else _count_marked
        counts[label] = counter(body) if status == 200 else 0
        if status in (200, 404):
            note = "  (404 not found for B: measured zero)" if status == 404 else ""
        else:
            errored = True
            note = "  (not a measured zero: endpoint errored, see D2)"
        print(f"  {label:42s} HTTP {status}  tenant-A docs visible to B: {counts[label]}{note}")

    # Columns have no read endpoint: inspect Elasticsearch for tenant-A column documents that are not
    # attributed to tenant A (an unscoped/shared store would serve these to any tenant it is bound to).
    def es_docs(index: str) -> list[dict[str, Any]]:
        try:
            hits = es.search(index=index, query={"query_string": {"query": f"*{MARK}*"}}, size=1000)["hits"]["hits"]
        except Exception:
            return []
        return [{"_index": h["_index"], "tenant_id": h["_source"].get("tenant_id")} for h in hits]

    print("\nElasticsearch placement of tenant-A documents (index, stored tenant_id):")
    es_counts: dict[str, int] = {}
    for label, index in {
        "columns": "dataobs-columns-v1*",
        "assets": "dataobs-assets-v1*",
        "job runs": "dataobs-job-runs-v1*",
        "lineage edges": "dataobs-lineage-edges-v1*",
        "column edges": "dataobs-column-lineage-edges-v1*",
        "events": "logs-dataobs.openlineage*",
    }.items():
        docs = es_docs(index)
        shared = [
            d
            for d in docs
            if d["tenant_id"] != TENANT_A or not (d["_index"].endswith(f"-{TENANT_A}") or label == "events")
        ]
        es_counts[label] = len(shared)
        print(
            f"  {label:14s} total={len(docs)} not-isolated-to-A={len(shared)} placement={sorted({(d['_index'], d['tenant_id']) for d in docs})}"
        )
    counts["columns (ES, not isolated to A)"] = es_counts["columns"]

    # 3. Tenant B ingests A's eventId with different content; tenant C (which has sent nothing) ingests A's
    # identical event. A separate tenant is used for the identical-content case so that the result is not
    # B's legitimate same-tenant deduplication against its own previous post.
    b_diff = _event("tenant_b_job", "tenant-b-run-1", [], [_dataset(SHARED_DATASET, "b_only_col")])
    r_diff = client.post("/api/v1/openlineage/events", json=b_diff, headers=_headers(TENANT_B))
    r_same = client.post("/api/v1/openlineage/events", json=a_event, headers=_headers(TENANT_C))
    same_body = r_same.json() if r_same.status_code < 300 else {}
    deduplicated = bool(same_body.get("deduplicated"))
    print("\nTenant B ingest with A's eventId:")
    diff_dedup = bool(r_diff.json().get("deduplicated")) if r_diff.status_code < 300 else False
    print(
        f"  different content: HTTP {r_diff.status_code} deduplicated={diff_dedup}"
        + (" (409 = existence oracle against A)" if r_diff.status_code == 409 else "")
    )
    print(f"  identical content (tenant C): HTTP {r_same.status_code} deduplicated={deduplicated}")
    es.indices.refresh(index="*dataobs*,logs-dataobs*", ignore_unavailable=True, allow_no_indices=True)
    shared_id = f"{SHARED_DATASET[0]}:{SHARED_DATASET[1]}"
    sa = client.get(f"/api/data-observability/assets/{_quote(shared_id)}", headers=_headers(TENANT_A))
    sb = client.get(f"/api/data-observability/assets/{_quote(shared_id)}", headers=_headers(TENANT_B))
    print(f"  shared dataset after B ingest: A sees HTTP {sa.status_code}, B sees HTTP {sb.status_code}")
    print(f"  shared asset docs: A={json.dumps(sa.json())[:200] if sa.status_code == 200 else None}")
    print(f"                     B={json.dumps(sb.json())[:200] if sb.status_code == 200 else None}")
    print(
        f"  shared asset documents identical for A and B (overwrite/merge): {sa.status_code == 200 and sa.json() == sb.json()}"
    )

    total = sum(counts.values())
    dedup_or_409 = r_diff.status_code == 409 or diff_dedup or deduplicated
    print("\nSUMMARY")
    for label, n in counts.items():
        print(f"  {label:42s} {n}")
    print(f"  total tenant-A docs visible to B            {total}")
    print(f"  B ingest deduplicated or 409 against A      {dedup_or_409}")
    if errored:
        print("RESULT: INCONCLUSIVE (a tenant-B read errored)")
        return 1
    print("RESULT:", "LEAK/DEDUP PRESENT" if total or dedup_or_409 else "ISOLATED")
    return 1 if total or dedup_or_409 else 0


if __name__ == "__main__":
    sys.exit(main())
