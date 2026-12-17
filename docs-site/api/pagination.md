# Pagination and filters
Two styles exist. A route's parameters in the [API reference](reference.md) show which one it uses. Defaults and maximums vary by route, so read them there.

## Cursor pagination (`/api/v1` lists)
Many `GET` routes take `limit` and `cursor`, for example `/api/v1/streams`, `/api/v1/jobs`, `/api/v1/monitors`, `/api/v1/pathways` and `/api/v1/data-products`. Most default to `limit` 50 with a maximum of 200. `/api/v1/assets` defaults to 100 with a maximum of 100. `/api/v1/kafka/clusters` defaults to 100 with a maximum of 1000 and its `cursor` is a numeric position.

Treat `cursor` as an opaque string. Pass back the `next_cursor` value from the previous response. A null `next_cursor` means no further page. Cursors are bound to the tenant and environment that issued them, so do not reuse one across scopes. Some list routes also accept filters (`search`, `health`, `state`, `severity`, `owner`) and `sort`. These differ per route.

List responses carry an `items` array and `next_cursor`. Some routes return a `pagination` object holding `limit` and `next_cursor` (for example data products). Check the route in the reference.

## Offset pagination (earlier endpoints)
`/rules`, `/quality/results`, `/lineage/nodes` and `/lineage/edges` take `limit` (default 100, maximum 1000) and `offset` (default 0). A few `/api/data-observability` list routes, `/api/v1/assets/search` and `/api/v1/findings` also declare `offset`. The response keeps its original key (`rules`, `results`, `nodes`, `edges`) and adds `count` and `pagination` with `limit`, `offset`, `returned`, `total` and `has_more`.

```bash
curl -H "Authorization: Bearer $TOKEN" -H "X-DataObs-Tenant: <tenant-id>" \
  "https://<api-host>/rules?limit=50&offset=0&dataset=orders"
```

## Empty versus unknown
An empty `items` array means the query matched nothing in your scope. It does not by itself mean a healthy or measured zero. Read the evidence-state fields on returned objects ([Evidence states](../concepts/evidence-states.md)).
