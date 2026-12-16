# Rules, quality and lineage endpoints
These endpoints sit outside `/api/v1`. They need the same bearer token and tenant headers as every protected call, except the health probes. Paths below are the ones in `openapi.json`.

## Health
`GET /health`, `GET /livez`, `GET /readyz` and `GET /startupz` are probes. They need no token.

## Rules
- `GET /rules` lists rules. Filters: `dataset`, `enabled`, `severity`, `check_type`. Offset pagination ([Pagination](pagination.md)).
- `POST /rules` creates or updates a rule and returns 201. Body fields declared in the schema: `rule_id`, `dataset`, `check_type` (or `type`), `enabled` (default true), `severity` (default `medium`) and `config`. The schema allows extra fields.
- `DELETE /rules/{rule_id}` deletes a rule.

## Quality results
- `GET /quality/results` lists results. Filters: `table`, `status`, `dataset`, `check_type`, `severity`, `run_id`.
- `POST /quality/results` records a result (fields include `table`, `check_name`, `status`, `score`, `details`).
- `GET /quality/results/{result_id}` reads one result.

## Lineage
- `GET /lineage/nodes` (filters `node_type` or `type`, `dataset`) and `GET /lineage/edges` (filters `source`, `target`, `relation` or `relation_type`).
- `GET /lineage/impact/{node_id}` returns downstream impact for a node.

## Data observability endpoints
`/api/data-observability/assets`, `/job-runs`, `/quality-runs`, `/quality-checks` and `/lineage/events` read and write asset, run, check and lineage-event records. See the reference for fields.

```bash
curl -H "Authorization: Bearer $TOKEN" -H "X-DataObs-Tenant: <tenant-id>" -H "X-Request-ID: req-123" \
  "https://<api-host>/quality/results?table=orders&status=fail&limit=20"
```

The earlier text of this page is [docs/api/rules-and-lineage-api.md](https://github.com/Jagadeeshck/DataObs/blob/main/docs/api/rules-and-lineage-api.md). It describes a local in-memory run and lists routes that differ from `openapi.json`. Where they disagree, `openapi.json` is correct.
