# Install with Helm

The chart is `helm/dataobs`. It packages the API, the Console, five independently configured workers, an optional bundled OpenTelemetry Collector and a migration hook. Per the chart README it is "functional but unvalidated, not production certified". <!-- claim: quote -->

!!! note "Profile"
    Only the `ephemeral-ci` profile has release evidence. Read [Supported platform profile](prerequisites-and-profile.md) first.

## Before you install

1. Provide an external Elasticsearch ([External Elasticsearch](external-elasticsearch.md)) and an OIDC provider ([OIDC and Keycloak](oidc-keycloak.md)).
2. Create the Kubernetes Secrets the chart references: Elasticsearch, application, OIDC, scanner and Kafka as applicable. No secret value belongs in values files. Only Secret names and keys are rendered.
3. Pin every image by digest. Digests take precedence over tags. Placeholder digests in production values intentionally fail the production guardrails.
4. Add explicit NetworkPolicy egress CIDRs for databases, Kafka, Connect, Schema Registry, OIDC, Elasticsearch and external OTel. NetworkPolicy is enabled and needs a compatible CNI.

## Install

```sh
helm lint helm/dataobs --kube-version 1.30.0
helm upgrade --install dataobs ./helm/dataobs -n dataobs --create-namespace -f helm/dataobs/values-production.yaml
```

`values-minimal.yaml`, `values-external-otel.yaml` and the visibly non-production `values-development.yaml` are overlays on the defaults. Values are validated against `values.schema.json`.

## What gets deployed

- API and Console: two replicas, rolling updates, topology configuration, PodDisruptionBudgets and optional HPAs. Default resources are starting points, not sizing evidence.
- Workers: one replica each by default. Leases exist in the pathway and Kafka runtimes, but horizontal scaling and rollout-overlap safety are not certified. <!-- claim: negated-or-quoted -->
- Migration Job: runs `python -m packages.elastic_store.cli apply` once as a pre-install and pre-upgrade hook, with a deadline and retained logs. Disable it only under a controlled external migration process.
- Console runtime configuration is a ConfigMap holding only the API URL and public OIDC settings. Elasticsearch is never exposed to the browser.
- Probes: API `/livez` and `/readyz`, Console `/healthz`, OTel port `13133`. Workers expose no HTTP service.

## Images

Supported in the profile: `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer`.

Opt-in and not supported: `monitor-runtime` and `scanner-worker`, both disabled by default (`monitorRuntime.enabled: false`, `scannerWorker.enabled: false`). Reasons are in the [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md): `monitor-runtime` reports not ready until a production observation provider exists. `scanner-worker` crash-loops because the chart mounts no scanner configuration.

## Uninstall

Uninstall removes the Kubernetes workloads and configuration. External Elasticsearch data and externally managed Secrets remain.

## Troubleshooting first checks

From [`docs/production/kubernetes-troubleshooting.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-troubleshooting.md): inspect `helm status`, events, Deployment conditions, migration Job logs and container logs. Check Secret names and keys, the Elasticsearch TLS CA and permissions, OIDC reachability, NetworkPolicy CIDRs and DNS, image pull authorization and resource pressure. A missing worker may be an intentionally disabled value.

Sources: [`helm/dataobs/README.md`](https://github.com/Jagadeeshck/DataObs/blob/main/helm/dataobs/README.md), `docs/production/kubernetes-installation.md`, `docs/production/kubernetes-configuration.md`.
