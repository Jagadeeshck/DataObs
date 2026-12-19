---
ledger: [platform.deployment]
---
# Known limitations
This page restates [`docs/release/known-limitations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) for the v1.0.0 release. If the two disagree, the repository file is authoritative. Nothing here declares a release decision.

## Evidence status
--8<-- "docs-site/generated/capability-platform.deployment.md"

## Scope of the release evidence
- One profile: `ephemeral-ci`. A single-node Kind cluster on a hosted runner, an external Elasticsearch with TLS and authentication, and a Keycloak identity provider. It is not a production or customer environment.
- Single node, small capacity, non-HA. No multi-node, multi-zone, HA or cloud-provider behavior is claimed.
- The only supported upgrade path is v1.0.0 -> v1.0.1 (hosted upgrade certification run 50140607914). There is no N-1 guarantee beyond it. For the v1.0.0 platform evidence, rollback is classified `rollback_not_applicable_first_release`. The upgrade phase also records a rolling restart and a `helm rollback` of Kubernetes resources, not Elasticsearch migrations.
- Disaster recovery is a bounded restore-to-clean-environment drill with no RPO or RTO claim.
- `independently_verified: true` means a separate workflow job re-verified the artifacts. It does not mean an outside organization verified them.
- Supported images: `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer`.

## Not covered
- Development, `standard-ha` and `production-ha` topologies are unvalidated.
- Capacity profiles other than small have no retained measurements.
- Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
- Upgrades other than v1.0.0 -> v1.0.1 are not certified. <!-- claim: docs/release/upgrade-policy.yaml current_evidence (run 50140607914) -->
- The platform decision does not cover every capability. Capability states are in [Capability status](../status/status-by-area.md).
- Provider-specific and cloud or database connector support is not claimed.

## Static evidence
Some security controls rest on evidence of class `hosted_static` (contract tests, configuration review, secret scan, workflow and dependency reports). Such evidence shows that the scanned configuration and code had no findings. It does not show runtime behavior, and an empty scan result is not proof of scanner coverage. See [`evidence-classes.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/evidence-classes.md).

## OpenLineage cross-tenant isolation
In v1.0.0 and v1.0.1, deployments where several tenants ingest OpenLineage events into one API instance could expose one tenant's lineage assets, columns, runs and edges to another tenant, and could drop or merge events of tenants that share an event id or dataset name (defects D1 to D3). These are fixed in the next release; the version is not yet assigned. Single-tenant installs are not exposed.

- Multi-tenant installs: data ingested before the fix cannot be safely re-attributed to a tenant. Treat it as untrusted and re-ingest. After the fix, a non-deployment tenant sees its lineage again only after its producers re-send events.
- Single-tenant installs keep reading their existing data. A replayed pre-fix event is projected once more.
- D4 remains a known limitation: asset, column and column-lineage-edge ids do not include the environment, so environments of one tenant that ingest the same dataset name merge. The fix needs a reindex or read-through plan and is deferred.
- Open follow-up, outside OpenLineage: the legacy graph routes `/lineage/nodes`, `/lineage/edges` and `/lineage/impact/{node_id}` still read the deployment tenant's legacy lineage index for every tenant. OpenLineage ingestion does not write to that index.

The repository file is authoritative for the full description.

## Known image vulnerabilities
A scan of the v1.0.0 images found no HIGH or CRITICAL findings in `api`, `console` and `quality-worker`. `kafka-observer` and `pathway-worker` each had 11 HIGH findings in Debian OpenSSL packages. The release gate enforces CRITICAL findings only. Operators who require zero HIGH findings should not deploy `kafka-observer` or `pathway-worker` from this release. The repository file names the CVE identifiers and says a later patch release is intended. That release is not published, and this documentation does not describe it as released.

## OpenLineage data is not isolated between tenants in one deployment
!!! danger "Multi-tenant deployments"
    OpenLineage data is not isolated between tenants hosted in one deployment (v1.0.0 and v1.0.1). The OpenLineage ingest service stores and reads every request under the deployment tenant (`settings.tenant_id`), not the tenant of the authenticated caller. In a deployment that serves more than one tenant, assets, columns, job runs and lineage edges from all tenants are written to the same indices and returned to any tenant, and the same dataset name from two tenants merges into one document. Event ids also omit the tenant, so one tenant's event can be deduplicated against another's. Single-tenant deployments (one tenant per installation) are not affected. Until a fixed release is available, run one tenant per deployment, or block the OpenLineage ingest endpoints `/api/v1/openlineage/events` and `/api/data-observability/lineage/events` at the ingress where several tenants are hosted. Assets and columns also merge across environments of one tenant; that is planned for a later release. The certified release evidence did not exercise OpenLineage ingest as one tenant and reads as another. <!-- claim: .agents finding D1-D3; source src/api/app.py OpenLineage service wiring -->

## No API surface for credential and recovery actions
v1.0.0 has no API endpoint for credential or recovery actions. They are operator procedures: [Credential rotation](credential-rotation.md), [Backup and restore](backup-restore.md), [Disaster recovery](disaster-recovery.md).

## Opt-in components outside the supported platform
- `monitor-runtime`: disabled by default (`monitorRuntime.enabled: false`). It reports not ready until a production observation provider exists. The ledger keeps `monitoring.runtime` at release readiness `blocked`. Automated monitors are not a v1.0.0 platform claim.
- `scanner-worker`: disabled by default (`scannerWorker.enabled: false`). The chart mounts no scanner configuration, so the worker exits with `FileNotFoundError` and crash-loops. No scanner or database-connector support claim is made.

## Identity provider requirements
- The API requires the `dataobs` scope and reads tenant access from the `dataobs_access` claim. Without them every request returns 401 and Console sign-in can fail with `invalid_scope`.
- The access token needs `sub`, `exp`, `iat`, `iss` and `aud`.
- Strong authentication for privileged actions needs the `acr` and `auth_time` claims.
- Only the Keycloak test realm was exercised. No identity-provider compatibility claim is made.

## Authorization model
Authorization uses identity-provider claims only. Role bindings are stored but inert. See [Privileged access](privileged-access.md).
