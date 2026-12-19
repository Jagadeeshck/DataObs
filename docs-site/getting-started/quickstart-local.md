# Local demo

!!! warning "Demonstration only"
    The Docker Compose stacks below are for evaluation. They are not the supported platform profile and make no production claim. See [Supported platform profile](../operator/prerequisites-and-profile.md).

## MVP stack

`RELEASE.md` names the MVP stack as the quickest local path. From a repository checkout:

```sh
cp .env.mvp.example .env.mvp
# edit .env.mvp: set ELASTIC_PASSWORD and DATAOBS_API_TOKEN, ELASTICSEARCH_VERSION=9.5.7, DATAOBS_VERSION=1.0.2
docker compose --env-file .env.mvp -f docker-compose.mvp.yml up --build
```

Per [`RELEASE.md`](https://github.com/Jagadeeshck/DataObs/blob/main/RELEASE.md), Elasticsearch starts first, then migrations run and exit, then the demo seed, the API (port `8080`) and the Console (port `3000`). Use your own values for the secrets in `.env.mvp`; never commit that file.

Stop the stack with `docker compose --env-file .env.mvp -f docker-compose.mvp.yml down`. Add `-v` to also delete the Elasticsearch data volume.

## Console demo with fixtures

```sh
docker compose -f docker-compose.console-demo.yml up -d --build
./scripts/demo_dataobs_console.sh
```

Per [`docs/demo/dataobs-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/dataobs-console.md), this demo pins Elasticsearch and Kibana `9.5.7`, creates two isolated tenant/environment fixtures and verifies summary, topology and SSE responses. The source states the fixture is demonstrative and not a deployment to run in production.

## Kibana dashboard demo

[`docs/demo/quick-demo.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/quick-demo.md) describes a separate Elastic POC demo (`./scripts/demo_up.sh`, `./scripts/demo_run.sh`) with Kibana dashboards. It does not use the Console. Treat it as legacy POC material, not product evidence.

## What the demos do not show

- No demo proves a capability is validated. Check [Capability status](../status/status-by-area.md).
- Demo data is synthetic. Do not read demo results as measured behavior of your systems.
