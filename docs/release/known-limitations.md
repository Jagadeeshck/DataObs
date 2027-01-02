# Known limitations: DataObs v1.0.3
The v1.0.0, v1.0.1 and v1.0.2 limitations are carried forward unless stated otherwise below. This document states what the release evidence covers and what it does not. The GO/NO_GO decision is determined by the hosted certification of the release commit and recorded in the GitHub release. Nothing in this file declares GO. A capability or platform claim is valid only where hosted evidence for the release commit supports it.
## Certified scope (ephemeral-ci)
The supported-platform evidence describes one profile, `ephemeral-ci`, and nothing larger.
* Infrastructure: a single-node Kind 1.30 cluster with Calico on a GitHub-hosted runner, an external Elasticsearch 9.5.7 with TLS and authentication, and a Keycloak identity provider. It is not a production or customer environment.
* Single node, small capacity, non-HA. No multi-node, multi-zone, HA or cloud-provider behavior is claimed.
* The supported upgrade paths are v1.0.0 -> v1.0.1 (hosted upgrade certification `team-0-upgrade-certification-v1.yml` run 50140607914 on the v1.0.1 release commit `57252e5d`) v1.0.1 -> v1.0.2 (run 50743680735 on the v1.0.2 release commit `5cf59e95`) and v1.0.2 -> v1.0.3 (run 53200439741 on the v1.0.3 release commit `f0eb0524`). Each installed the released predecessor by its pinned digests and upgraded in place, and covers only the exact digests its run records. The first two runs also rolled back and re-upgraded. v1.0.2 -> v1.0.3 is forward-only: its rollback class is `blocked_by_migration` and its rollback and re-upgrade stages are recorded as `not_applicable` (see below). There is no direct certification of a path that skips a release (for example v1.0.0 -> v1.0.2 or v1.0.1 -> v1.0.3). The v1.0.0 supported-platform evidence itself is same-version only (`upgrade_source: null`). No N-1 claim exists beyond these three single-step upgrades, and there is no downgrade or rollback guarantee beyond the Kubernetes-resources rollback that run exercises. For the same-version platform evidence, rollback is classified `rollback_not_applicable_first_release`. The supported-platform upgrade phase additionally records a rolling restart and a `helm rollback` to the pre-upgrade revision of the same chart version (Kubernetes resources only; Elasticsearch migrations are not reversed).
* Disaster recovery is a bounded restore-to-clean-environment drill. There is no measured RPO or RTO and no RPO/RTO claim.
* `independently_verified: true` in `supported-platform.json` means a separate workflow job and script (`scripts/release/verify_supported_platform.py`, `verification_scope: separate-job`) re-verified the artifacts. It does not mean verification by a separate organization or person.
* Supported and signed images: `api`, `console`, `quality-worker`, `pathway-worker` and `kafka-observer`. `monitor-runtime` and `scanner-worker` are opt-in, disabled by default and outside the supported set (see below).
## Forward-only upgrade v1.0.2 to v1.0.3: rollback is blocked by migrations
Upgrading v1.0.2 to v1.0.3 applies migrations `0042_kafka_observer_lease_mapping_fields` and `0043_lineage_impact_evaluation_mapping_fields`. They are additive and move the stored terminal migration from `0041_privileged_access_grants` to `0043_lineage_impact_evaluation_mapping_fields`. The path is forward-only and its rollback class is `blocked_by_migration`. It is never `application_only_*`.
* Why: the v1.0.2 registry does not know the stored ids 0042 and 0043. Its migration status lists them in `unknown_orphaned_applied_ids` and sets `ready: false`, so `/readyz` returns 503. After `helm rollback` the v1.0.2 pods never become ready until the two records are removed.
* Certification: the upgrade certification (run 53200439741 on the v1.0.3 release commit `f0eb0524`) records the rollback and re-upgrade stages of this path as `not_applicable`. They are neither passes nor skips. The upgrade, migration-state, checksum-immutability, terminal-equals-target and post-upgrade readiness checks stay strict. No rollback to v1.0.2 is certified.
* Manual recovery for an operator who must go back to v1.0.2 (not a supported rollback; run it only in a maintenance window):
  1. Take and validate an Elasticsearch snapshot first. Do not continue without a restorable snapshot.
  2. Run `helm rollback` to the v1.0.2 revision (or `helm upgrade` to the v1.0.2 chart).
  3. In the migration state index `dataobs-system-migrations-v1`, delete exactly the documents with ids `0042_kafka_observer_lease_mapping_fields` and `0043_lineage_impact_evaluation_mapping_fields`, for example `DELETE /dataobs-system-migrations-v1/_doc/<id>?refresh=true` for each id. Do not delete any other document and do not edit checksums of the remaining records.
  4. Confirm `/readyz` returns 200 with migrations ready on the v1.0.2 pods.
* The 0042 and 0043 mappings and any data written to the new fields remain in the indices and templates. They are additive and are not reversed. A later upgrade to v1.0.3 applies the two migrations again from the removed records.
## Static evidence (`hosted_static`)
Some security controls rest on evidence of class `hosted_static` (contract tests, configuration review, secret scan, workflow security and dependency reports). Per `docs/security/evidence-classes.md` such evidence may support `hosted_tested` and never a higher state. It shows that the scanned configuration and code had no findings. It does not show runtime behavior, and an empty scan result is not proof of scanner coverage.
## Not covered
* Development, standard-ha and production-ha topologies remain unvalidated.
* Capacity profiles other than small lack retained exact-SHA measurements.
* Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
* A supported predecessor exists only when `docs/release/upgrade-policy.yaml` records hosted upgrade evidence. v1.0.0 is that predecessor for v1.0.1 only after that record exists.
* DR procedures contain manual and operator boundaries.
* Functional simulation cannot satisfy hosted HA, recovery, isolation or DR evidence.
* The platform decision does not certify every Team 1 to Team 5 integration or capability. Capability states stay independently governed in `docs/product/capability-ledger.yaml`. Only the capabilities in `docs/release/beta-1-certification-manifest.yaml` were certified, and `team4.aws-collector` is optional and had no qualifying run.
* Provider-specific and cloud/database connector support is not claimed (see `scanner-worker` below).
## v1.0.3 limits
These are limits of v1.0.3, stated as limits and not as promises.
* Quality SQL checks need a configured connection. Real connection resolution is not implemented, so SQL-backed checks report `NOT_CONFIGURED`. `NOT_CONFIGURED` results do not yet reach the Command Center, and the Console does not render the status.
* The legacy `/lineage/*` routes and the Asset 360 lineage tab remain empty, and the Command Center lineage count is not fed.
* Elasticsearch heap, watermark, latency and rejected-write metrics, DataObs self-telemetry and PostgreSQL metrics remain `unknown`. Only the Elasticsearch cluster component state is measured, from `_cluster/health`.
* The jobs and runs lists read at most 1000 documents per tenant, unsorted.
* A retry after a partial OpenLineage write is deduplicated and may leave projections missing.
* A persisted impact analysis is returned for an identical request until its retention ends.
* Assets whose ids end in `/graph`, `/impact` or `/columns/<x>` are not reachable through the bare asset route.
* Incident suppression and correlation data that v1.0.2 wrote to the non-bootstrapped names `dataobs-incident-suppressions-write` and `dataobs-incident-correlations-write` is orphaned, because v1.0.3 uses the bootstrapped `-v1` aliases. Check with `GET _cat/indices/dataobs-incident-*-write?v` and look for indices named exactly those two names (the bootstrapped `-v1-write` aliases can match the pattern and are not orphans). Take a snapshot first, then remove only those indices.
* The Elasticsearch rollover privilege that migration 0043 needs on a secured cluster has not been proven on a hosted secured run.
* The fixable-HIGH base-image CVE list for v1.0.3 comes from the certification scan of the release commit, not from the v1.0.2 list below.
## OpenLineage cross-tenant isolation (D1-D3 fixed in v1.0.2; D4 open)
Affected v1.0.0 and v1.0.1 in deployments where more than one tenant ingests OpenLineage events into one API instance. Single-tenant installs (request tenant equal to the deployment tenant, `DATAOBS_TENANT_ID`) were not exposed. D1-D3 and the legacy graph routes are fixed in v1.0.2.
* D1: the OpenLineage service used one store bound to the deployment tenant for every request. Assets, columns, job runs, lineage edges and column edges of all tenants shared the `*-v1-<deployment tenant>` indices and were read back without a request-tenant filter. Same-named datasets of two tenants overwrote each other.
* D2: some lineage lookups resolved to unsuffixed indices (`dataobs-lineage-edges-v1`, `dataobs-job-run-current-v1`) that nothing writes to, and id lookups did not check the tenant.
* D3: the OpenLineage event id and content fingerprint did not include tenant or environment, so tenant B's event could be deduplicated or rejected (409) against tenant A's event.
* Workaround for v1.0.0 and v1.0.1 multi-tenant deployments until they are upgraded to v1.0.2: run one tenant per deployment, or block `/api/v1/openlineage/events` and `/api/data-observability/lineage/events` at the ingress. The v1.0.0 and v1.0.1 release evidence did not exercise OpenLineage ingest as one tenant and reads as another.
* Fixed in v1.0.2: the store is resolved from the authenticated tenant, job-run and lineage-edge lookups use the tenant-suffixed indices the writers use, id lookups reject documents of another tenant, and the event id and fingerprint include tenant and environment. The v1.0.2 platform tenant phase includes an OpenLineage cross-tenant check; its result comes from the hosted evidence of the release commit, not from this file.
* Upgrade impact, multi-tenant installs: documents already merged into `*-v1-<deployment tenant>` and the shared job-definition, column-lineage-edge and event indices cannot be safely re-attributed, because asset and column ids carry no tenant and `tenant_id` was overwritten at write time. After the fix a non-deployment tenant does not see its pre-fix lineage until its producers re-send events, and the deployment tenant still sees the merged set, which can include other tenants' data. Treat pre-fix OpenLineage data in such installs as untrusted and re-ingest. There is no automatic fallback read, because it would reopen the leak.
* Upgrade impact, single-tenant installs: existing data keeps reading from the same indices. A producer that replays a pre-fix event after the upgrade is projected once more (its event id changed), which increments the run `event_count` once.
* D4 (known limitation, not fixed in v1.0.2 or v1.0.3): asset, column and column-lineage-edge ids do not include the environment, so two environments of one tenant that ingest the same dataset name merge into one asset. Fixing it needs a reindex or read-through plan and is deferred to a later release.
* The legacy graph routes `/lineage/nodes`, `/lineage/edges` and `/lineage/impact/{node_id}` read the request-tenant store since v1.0.2. A tenant other than the deployment tenant gets an empty result and cannot read the deployment tenant's legacy graph (data written by `scripts/migrate_to_es.py`). They are scoped to the tenant, not to the environment. Covered by `tests/test_openlineage_tenant_isolation.py`.
* Lineage environment isolation (fixed in v1.0.3, #494): in v1.0.0 through v1.0.2 the lineage edge reads `/api/v1/lineage/{id}/upstream`, `/downstream`, `/impact`, `/columns/{column}/upstream` and `/api/data-observability/assets/{id}/lineage` did not filter by environment (in v1.0.2 they filtered by tenant; v1.0.0 and v1.0.1 had the tenant defect D1 to D3), so a request for one environment returned the edges of every environment of that tenant. v1.0.3 filters on the request environment as well. The v1.0.2 tenant filter is unchanged. A principal without an environment sees only edges recorded without one. D4 is unchanged.
## Known vulnerabilities (HIGH, no CRITICAL at v1.0.0)
### v1.0.0 findings (fixed in v1.0.1)
The v1.0.0 image policy enforced CRITICAL findings only; HIGH findings were recorded in each image's `trivy-report.json`
and did not fail the gate. A Trivy 0.76.2 scan of the v1.0.0 images (vulnerability DB of 2026-12-16 13:30 UTC,
HIGH/CRITICAL, fixed only) found:
* `api`, `console`, `quality-worker`: no HIGH or CRITICAL findings.
* `kafka-observer`, `pathway-worker`: 11 HIGH findings each in Debian OpenSSL packages (`libssl3t64`, `openssl`,
  `openssl-provider-legacy`; CVE-2026-107494, CVE-2026-124709). Fixed package versions exist.
* `scanner-worker` (not released, see below): HIGH CVE-2026-150246 in `login.defs`/`passwd` (shadow-utils).
v1.0.1 rebuilds `kafka-observer` and `pathway-worker` with `apt-get upgrade` to pick up the fixed OpenSSL packages.
Operators who require zero HIGH findings should not deploy `kafka-observer` or `pathway-worker` from v1.0.0.
### v1.0.1 policy
* The release image gate now fails on CRITICAL findings and on HIGH findings that have a fix (`severity: HIGH,CRITICAL`,
  `ignore-unfixed: true`), in both `beta-1-release-candidate.yml` and `team-0-first-supported-platform-release-v1.yml`
  ("Enforce vulnerability policy (all CRITICAL)" and "Enforce vulnerability policy (fixable HIGH)").
* HIGH findings with no upstream fix are not blocked. They stay recorded in each image's `trivy-report.json`.
* `scanner-worker` CVE-2026-150246 still applies to that unreleased image; it is not addressed in v1.0.1.
* The v1.0.1 image scan results come from the hosted reports of the release commit, not from this file.
## v1.0.0 migration Job cannot pull from a private registry (fixed in v1.0.1)
The v1.0.0 chart's migration hook Job sets no `imagePullSecrets`. With a private registry the Job pulls without credentials and the install fails at the `pre-install` hook. Workaround for installing v1.0.0: before `helm install`, add the pull secret to the namespace's `default` ServiceAccount, which that Job uses:
```
kubectl -n <namespace> patch serviceaccount default --type merge -p '{"imagePullSecrets":[{"name":"<pull-secret>"}]}'
```
v1.0.1 sets `imagePullSecrets` on the migration Job and the OpenTelemetry collector. The hosted v1.0.0 to v1.0.1 upgrade certification applies this workaround when it installs v1.0.0.
## Migration Job does not run on `helm upgrade` (v1.0.0 to v1.0.2 charts; fixed in v1.0.3)
The chart's migration Job was annotated as a `pre-install` hook only because of an unquoted comma in a YAML flow mapping. On a `helm upgrade` with these charts no migration Job is created. An upgrade that brings new Elasticsearch migrations leaves them unapplied and the new API stays unready until the migrations are run manually. v1.0.3 quotes the annotation so the Job runs on install and upgrade.
## Released chart metadata carries the candidate version (v1.0.0 and v1.0.1 only; fixed from v1.0.2)
The published chart is the staged, signed package promoted by digest, so its `Chart.yaml` keeps the metadata it was
packaged with during certification. The v1.0.0 chart (`ghcr.io/jagadeeshck/charts/dataobs:1.0.0`, digest
`sha256:9bccb103…`) reports `version: 1.0.0-rc.1-run49811688762` and `appVersion: 1.0.0-rc.1`, so `helm list` shows
those values. v1.0.1 has the same property (`1.0.1-rc.1-run<platform run>`). Both keep their recorded metadata: the
digests are immutable and are not rebuilt or re-signed. The images, digests and behavior are the released ones.
Fixed from v1.0.2: the staging workflow packages the chart with `version` and `appVersion` set to the final `X.Y.Z`. That
signed, certified package is promoted unchanged, so `helm list` shows `X.Y.Z`. In staging the chart tag `X.Y.Z` is
shared by every run of one release, so each run also gets a run-scoped tag `run-<run_id>-<attempt>`. Evidence and
release authorization reference the chart by digest only. Release refuses to promote a staged chart whose `Chart.yaml`
is not final metadata.
## Credential and recovery actions have no API surface
v1.0.0 exposes no API endpoint that performs credential or recovery actions, and the hosted audit-coverage evidence asserts their absence from the OpenAPI document. These actions are operator procedures (see `docs/operations/credential-rotation.md`, `docs/operations/backup-and-restore.md` and `docs/operations/disaster-recovery.md`). They are not claimed as API features and are not audited through API events.
## monitor-runtime is not part of the v1.0.0 supported platform
* `monitor-runtime` is opt-in (`monitorRuntime.enabled: false` in `values.yaml` and `values-production.yaml`) and is
  not built, staged, signed, verified or promoted in the v1.0.0 platform and release workflows. It is absent from
  `supply_chain.REQUIRED_COMPONENTS`, so `supported-platform.json` and its verifier neither list nor expect it.
* Reason: the runtime reports not ready ("no production observation provider is configured") until a production
  observation provider exists. The readiness rule is unchanged and must not be weakened to make it pass.
* The capability ledger keeps `monitoring.runtime` at `release_readiness: blocked`. Automated monitors are not a
  v1.0.0 platform claim.

## scanner-worker is not part of the v1.0.0 supported platform
* `scanner-worker` is opt-in (`scannerWorker.enabled: false` in `values.yaml` and `values-production.yaml`) and is not
  built, staged, signed, verified or promoted in the v1.0.0 platform and release workflows. It is absent from
  `supply_chain.REQUIRED_COMPONENTS`, so `supported-platform.json` and its verifier neither list nor expect it.
* Reason (defect 15): the worker runs `python -m services.scanner_worker.cli --config /etc/dataobs-scanner/config.yaml run`,
  and the chart mounts no scanner source configuration, so it exits with `FileNotFoundError` and crash-loops. Mounting
  a scanner config needs a Team 4 source/credential contract and is out of scope for v1.0.0.
* The packaged-provider and PostgreSQL scanner capabilities keep their existing ledger status. No scanner or
  database-connector support claim is made for v1.0.0.
## Identity provider must issue the `dataobs` scope and `dataobs_access` claim
* The API requires scope `dataobs` (`auth.oidc.required_scopes`) and reads tenant access from the `dataobs_access` claim.
  A deployment whose identity provider does not issue them gets HTTP 401 for every request, and the Console sign-in can fail
  with `invalid_scope`. Configure the provider as described in `docs/security/oidc-configuration.md`.
* The API also requires `sub`, `exp`, `iat`, `iss` and `aud` in the access token (a token without `sub` gets 401 `mandatory_claim_missing`;
  the denial log names the missing claim). The Keycloak test realm defines the `basic` scope for `sub`.
* Strong authentication for privileged actions needs the `acr` and `auth_time` claims, which the identity provider must issue.
* Only the Keycloak test realm used by platform certification is exercised. No identity-provider compatibility claim is made.

## Authorization uses IdP claims only; role bindings are inert (SEC-PRIV-001, SEC-PRIV-002)

Authorization uses IdP claims only and role bindings are inert; standing privileged roles are governed by the IdP; v1.0.0 adds just-in-time elevation on top.

* `require_auth` derives permissions from validated token claims only. `AuthorizationResolver` and the
  role-binding lookup are not called from the request path, so `/api/v1/iam/role-bindings` CRUD stores data that
  does not change effective authority. `DATAOBS_AUTHORIZATION_SOURCE` is validated at startup but not read at runtime.
* Standing privileged roles (`platform_admin`, `tenant_admin`, `privileged_access_approver`,
  `credential_approver`, `security_auditor`) are therefore governed by IdP group membership.
* v1.0.0 adds time-boxed, independently approved just-in-time elevation (`/api/v1/iam/privileged-access/requests`)
  and break-glass (`/api/v1/iam/break-glass/requests`) on top. Role-binding POST/PATCH reject the privileged role set
  with 403 `privileged_role_requires_grant` unless an active covering grant exists.
* Wiring `AuthorizationResolver` into the request path is a v1.1 item. `tests/security/test_privileged_access_controls.py`
  fails if it becomes reachable from `require_auth` without this section and the control text being updated.
* Hosted evidence for SEC-PRIV-001/002 is recorded in the security compliance evidence of the certification run on S4 (see `docs/security/security-evidence-sources.yaml`). The `dataobs_access`-claim model is what that evidence tests. Strong-authentication actions additionally need the `acr` and `auth_time` claims from the identity provider.
