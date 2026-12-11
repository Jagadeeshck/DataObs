# Elastic Stack 9.6.0 compatibility report (Team 0, track for v1.1, NOT v1.0.0)

Base: `origin/main` 7ac3f4a. Branch: `team-0/elastic-9-6-compat`. Nothing pushed, no PR, no hosted workflow dispatched.
Evidence is LOCAL (Docker); it does not certify anything on a hosted runner.

## 1. Result in one paragraph

None of the five 9.6.0 breaking changes breaks DataObs. All 39 migrations (terminal `0039_kafka_observer_strict_mapping_fields`) apply cleanly on a real 9.6.0 node with the 9.6.0 Python client, `doctor` reports `ready: true`, and the data-stream lifecycle behaviour is identical to 9.5.5. No storage change is needed, so **no new migration was added**. The only breakage found came from the version switch itself: two machine-read manifests (`evidence/beta-1-rc1-release-manifest.json`, `docs/release/beta-1-certification-manifest.yaml`) still carried 9.5.5 and made two release-contract tests fail (fixed below).

## 2. Breaking changes: impact on DataObs

Probe method: two disposable single-node, security-off, basic-licence containers (`9.5.5` on :19295, `9.6.0` on :19296), the same `python -m packages.elastic_store.cli apply` run against both with the 9.6.0 client (`elasticsearch==9.6.0` in a throwaway venv), then identical API probes. Containers removed afterwards.

| 9.6.0 change | DataObs code touched | Impact | Evidence |
|---|---|---|---|
| Metrics data streams' default lifecycle moves to DLM (`data_streams.lifecycle.prefer_by_default.metrics_enabled=true`) | `packages/elastic_store/registry.py:388-415` `_ensure_data_stream_template` (priority-500 template per `metrics-dataobs.*` / `logs-dataobs.*`, sets no lifecycle); `registry.py:604-626` contract streams use ILM `index.lifecycle.name` | **None for DataObs streams.** The priority-500 DataObs template overrides the built-in `metrics@` defaults, so the new default never applies. Identical on both versions: plain streams `next_generation_managed_by: Unmanaged`, `prefer_ilm: true`; contract streams stay ILM-managed (`dataobs-logs-dataobs-incident-followup-event-2555d`). Only streams created by Elastic integrations without a DataObs template (APM `metrics-apm.*` from `docker-compose.yml` apm-server) pick up DLM. | `/tmp` probe output reproduced in section 6 |
| Setting to enable minimum lifecycle (`data_streams.lifecycle.minimum.enabled`) | none (no cluster settings written by DataObs) | None. Default is `true` on 9.6.0. | `_cluster/settings?include_defaults` on 9.6.0 |
| Configurable ingest-pipeline limits (`ingest.pipeline.max_pipeline_size=1mb`, `max_pipelines=10000`, `max_total_metadata_size=25mb`) | `config/elasticsearch/server/bootstrap.py:69-73` puts the one pipeline in `ingest-pipeline.json`; `registry.py:414` only sets `index.default_pipeline: _none` | None. The only pipeline file is 1,923 bytes (limit 1 MB). Absent on 9.5.5. | defaults dump + `wc -c` |
| `array`/`binary` API formats for `dense_vector` | migration `0035_asset_semantic_search` (`manifest.py:2782`) | None. 0035 maps `text`/keyword fields only; no `dense_vector` or `semantic_text` exists in `packages/`, `src/`, `services/` (`services/product_query/asset_search_repository.py:15` says the semantic layer is future). Migration applied on 9.6.0. | grep + apply |
| ILM skips lookup indices | no `index.mode: lookup` anywhere | None. | grep |

Other checks:

* **Python client**: `requirements.txt`, `requirements-poc.txt` and the pre-fetch in `.github/workflows/reusable-backend-validation.yml` moved to `elasticsearch[async]==9.6.0` (the 9.x client has the same keyword-only API; the whole migration suite and ES integration jobs run on it in local CI).
* **OTel collector** (`config/otel-collector-config.yaml:360-376`, helm `templates/otel-collector.yaml`): exporter is `mode: ecs` into `dataobs-{traces,logs,metrics}`; unaffected. The spanmetrics connector already has `exemplars.enabled: true` (line 469), so exemplars are produced today but not stored in an exemplar data stream.
* **Kibana 9.6.0** (probe container sharing the ES network): `/api/status` available; `POST /api/data_views/data_view` and `POST /api/saved_objects/_import?overwrite=true` (the calls in `src/poc/bootstrap_kibana.py:69,90`) succeed; `GET /api/workflows/workflow/{id}` is routed and returns 403 "basic licence does not support Workflows" (same Enterprise gate the integration already documents). `POST /api/cases` returned 500 only because my probe Kibana had no `xpack.encryptedSavedObjects.encryptionKey`; **Cases/Workflows against 9.6.0 are NOT verified** and need an Enterprise-licensed, keyed stack (owner: Team 3).
* **Pre-existing, not 9.6-caused (finding for Team 0)**: the non-contract `metrics-dataobs.*` / `logs-dataobs.*` streams created by `_ensure_data_stream_template` are `Unmanaged` on 9.5.5 and 9.6.0 alike: no rollover and no retention. Only the 30 contract streams (`data_stream_contracts`) have ILM. Fixing it is an additive forward migration (next free ID `0040`) and is not required for 9.6.0, so it was not added here.

## 3. Active-pin switch (scripted, exact)

`.agents/tasks/elastic-9-6/bump_pins.py` rewrites only the exact tokens `9.5.5` (stack) and `elasticsearch[async]==9.5.0` (client) in tracked files, skipping `evidence/`, `certification/`, `docs/`, `.kiro/`, `.agents/`, `README*`, `RELEASE.md`, `ui/`, `services/`, and comment lines in tests. 92 files changed: 45+ workflows (images, version asserts, evidence JSON literals), all `docker-compose*.yml`, `.env*`, `scripts/{certification,release,security,deployment}`, `src/api/platform_lifecycle_routes.py`, `integrations/elastic/workflows/definitions/dataobs-incident-case-triage-v1.yaml` (`supportedKibanaVersion`), tests, requirements.

Hand edits, each exact: `docs/release/compatibility-matrix.yaml` gets an additive `exact: 9.6.0` entry (`compatible_but_unvalidated`, 9.5.5 retained); `evidence/beta-1-rc1-release-manifest.json` key `Elasticsearch_version`; `docs/release/beta-1-certification-manifest.yaml` (`target_elasticsearch_version` and 19 `expected_elasticsearch_version`, via anchored `sed`).

Deliberately NOT changed (classified as historical or claims, not active pins): `RELEASE.md` (`scripts/release/release_metadata.py` itself is changed); `docs/**` prose and capability ledger; `evidence/team-0-*`; `certification/evidence/*`; `docs/release/supported-platform-matrix.yaml`, `first-supported-platform-candidate.yaml`, `dataobs-release-manifest.example.json`, `team-0-*` release notes (platform-support claims, which only a human/hosted certification may change; they currently still say 9.5.5 unvalidated); `.kiro/` metadata; migration files (no 9.5.x token in them). No migration or checksum changed (`git diff` touches no `packages/elastic_store/*`).

**Release impact**: `scripts/release/release_metadata.py` now says 9.6.0, so on this branch the release manifest validator expects 9.6.0. This branch must never be the v1.0.0 certification candidate; v1.0.0 stays on main/9.5.x. Merge only after v1.0.0 ships, after the 9.5.7 bump (other session) lands, rebasing the pin script rather than the diff.

## 4. Feature adoption candidates

All are v1.1+ and need a product decision. Licence tier is per Elastic's subscription matrix; verify before commitment.

| Candidate | Finding on 9.6.0 | Value | Licence | Risk | Suggested owner |
|---|---|---|---|---|---|
| **ES\|QL `FIELD_EXTRACT` over `flattened`** (GA in 9.6) | Probe on both versions: `EVAL x = FIELD_EXTRACT(attrs, "messaging.system")` then `STATS ... BY x` works and returns grouped values; dotted access (`attrs.messaging.system`) is still rejected with "Unknown column" (HTTP 400). It already ran on 9.5.5, so 9.6 changes the support status, not the capability. | Query/aggregate DataObs flattened fields (`document` at `manifest.py:1317`, `labels`/`annotations`/`metadata`/`evidence`/`correlation_features` and ~35 more) and flattened OTel attributes without remapping or strict-mapping loosening. Enables lineage/evidence slices and facet counts in one query. | Basic (ES\|QL). | Low-medium. Tenant isolation must be an explicit `WHERE tenant_id == ... AND environment == ...` before extraction; extracted values are untyped keywords/strings. DataObs has no ES\|QL client path today, so it is a new query layer. | Team 2 (lineage/Data Product) with Team 0 review for tenant filter and DLS |
| **OTLP metric exemplars** (`exemplars-otel@template`, `exemplars-prometheus@template` exist on 9.6.0, absent on 9.5.5) | Templates verified present. Collector already emits exemplars (`config/otel-collector-config.yaml:469`) but exports `mode: ecs` to `dataobs-metrics`; nothing stores or reads exemplars. | Click from a slow metric bucket to the exact trace: trace-metric correlation for Pipeline Observability and incident evidence. | Not yet verified; assume Basic for ingest, confirm. | Medium. New `exemplars-*` pattern is outside the tenant DLS role names (`config/elasticsearch/tenant/tenant-bootstrap.py:62-70`) and the pathway worker allowlist (`services/pathway_worker/repository.py:33`); need tenant tagging, retention, and role updates before any use. Collector exporter mode must support exemplars (verify with the pinned collector, 0.99.0 in POC config is old). | Team 1 (streams/pathways) + Team 0 (roles, retention) |
| **ES\|QL Data Federation** (tech preview) | Not exercised; requires an Enterprise licence that the probe did not have. | Query external lakehouse/object-store data from Elasticsearch for FinOps/cost and warehouse comparisons. | Enterprise. | High for first release: tech preview, licence gate, new data egress and tenant boundary questions. Must be labelled tech preview in any UI/doc. Do not claim support. | Team 4 + Team 0 (design only) |
| `match_phrase` on runtime expressions (tech preview) | Not exercised. | Marginal for DataObs. | Basic. | Tech preview. | none |
| PromQL additions | Not exercised. | Only relevant if Prometheus remote-write ingest is added. | n/a | n/a | none |

Recommendation: first adopt FIELD_EXTRACT behind a small read-only repository (no storage change), then design exemplars storage as a migration-backed `exemplars-dataobs.*` contract with tenant fields, rather than writing to the built-in `exemplars-otel-*` unscoped.

## 5. Full local CI on the branch commit

Command (from the worktree): `.venv/bin/python scripts/ci/local_ci.py --sha <sha> --event pull_request --cold-cache`. Logs under `.local-ci/<run>/logs`. `.venv` in the worktree is a symlink to the main checkout's venv (ignored via info/exclude; not committed).

Runs, in order:

1. `local-20261210-124900` @ `bfbf785`: invalid. Docker killed runner containers mid-run (`docker run` exit 125, pip install exit 137); infrastructure, not code. Not counted.
2. `local-20261210-125310` @ `bfbf785`: real findings.
   * `python-quality`: Ruff failed, 3 errors, all in my own `bump_pins.py` (unused import, formatting). Fixed.
   * `incident-automation` (unit tests): `tests/release/test_beta_rc1_release_contract.py::test_certification_manifest_is_bound_to_real_producers` and `tests/certification/test_beta_product_integration.py::test_manifest_workflows_artifacts_and_release_metadata_are_consistent`: "Elasticsearch version is incorrect" for every producer, because `release_metadata.py` moved to 9.6.0 while the two manifests above still said 9.5.5. Fixed by the two exact manifest edits. This confirms the manifest-vs-metadata consistency gate works.
   * `integration-tests`, `postgres-vertical-slice`, `console-backend-contract` were skipped (depend on `python-quality`), so they had not yet run.
   * `team0-gate0-evidence` failed only as a consequence ("mandatory Team 0 checks failed or skipped").
   * Passing in that run: data-product-membership-contracts, incident-migration-occ-gate (real 9.6.0 ES, 378s), docker-validation, terraform-helm, image-security, console-quality, documentation-truth-gate, certification-contracts, certification-migrations-incidents, certification-postgres, certification-kafka, certification-openlineage-product, certification-security, certification-browser.
3. Final run on the fix commit: see section 5a.

Other local observation: `tests/workflows/test_resolve_ci_base.py` (3 tests) fails when run directly in the worktree with `fatal: ambiguous argument 'HEAD'`; it passes inside the CI job (isolated worktree), so it is a local-checkout artefact, not a 9.6 effect.

### 5b. Clean full rerun (supersedes 5a)

Run `local-20261211-083836` @ `491b910` (cold cache, Docker 10 CPUs / 23.6 GB, shared lock held): **all 21 jobs success, `failed: none`**. data-product-membership-contracts 82s, incident-migration-occ-gate 465s, python-quality 504s, docker-validation 6s, terraform-helm 187s, image-security 188s, incident-automation 381s, console-quality 147s, documentation-truth-gate 68s, certification-contracts 56s, integration-tests 229s, postgres-vertical-slice 287s, console-backend-contract 51s, certification-migrations-incidents 192s, certification-postgres 281s, certification-kafka 318s, certification-openlineage-product 272s, certification-security 248s, certification-browser 551s, team0-gate0-evidence 17s, certification-summary 24s. Local evidence only, not hosted exact-SHA evidence. Section 5a below is kept as history of the interrupted run.

### 5a. Interrupted run

Run `local-20261210-151529` @ `e9902b4c2a04f3b7cc1209f307002a6b08231236` (code commit; this report is added in a docs-only commit on top). Local evidence only.

| Job | Result |
|---|---|
| data-product-membership-contracts | success (77s) |
| incident-migration-occ-gate (real ES 9.6.0) | success (532s) |
| python-quality | success (1020s) |
| docker-validation | success (13s) |
| terraform-helm | success (900s) |
| image-security | success (239s) |
| incident-automation (unit tests, previously failing) | success (629s) |
| console-quality | success (256s) |
| documentation-truth-gate | success (294s) |
| certification-contracts | success (118s) |
| integration-tests | **failure, environmental**: exit 255 in "Run integration tests"; the log then shows `failed to connect to the docker API at unix:///Users/.../.docker/run/docker.sock`. The Docker daemon went away during the job (other sessions were running concurrent local CIs on the same 11.6 GiB Docker VM). The migration step before it applied all 39 migrations on 9.6.0. |
| postgres-vertical-slice, console-backend-contract, certification-migrations-incidents, certification-postgres, certification-kafka, certification-openlineage-product, certification-security, certification-browser, team0-gate0-evidence, certification-summary | **failure in 3-7s each**: the Docker daemon was unreachable; no test executed. These are NOT test results and NOT passes. |

In the earlier run `local-20261210-125310` (commit `bfbf785`, before the manifest fix) certification-migrations-incidents, certification-postgres, certification-kafka, certification-openlineage-product, certification-security and certification-browser all passed on 9.6.0, but that is not evidence for the final commit.

**Status of this run: INCOMPLETE (superseded by 5b).** A clean rerun is needed once the shared Docker host is idle (the runner refuses busy ports, and other sessions' local CIs were running continuously when I stopped waiting). Command: `.venv/bin/python scripts/ci/local_ci.py --sha <commit> --event pull_request --cold-cache`.

## 6. Probe evidence (raw)

```
9.5.5 metrics-dataobs.freshness-probe {ilm_policy: None, lifecycle: None, next_generation_managed_by: Unmanaged, prefer_ilm: True}
9.6.0 metrics-dataobs.freshness-probe {ilm_policy: None, lifecycle: None, next_generation_managed_by: Unmanaged, prefer_ilm: True}
9.5.5 contract logs-dataobs.incident-followup-event-probe {ilm_policy: dataobs-logs-dataobs-incident-followup-event-2555d, ILM}
9.6.0 contract logs-dataobs.incident-followup-event-probe {same}
9.6.0 exemplars templates: exemplars-prometheus@template, exemplars-otel@template (9.5.5: none)
9.6.0 defaults: ingest.pipeline.max_pipeline_size=1mb max_pipelines=10000 max_total_metadata_size=25mb;
      data_streams.lifecycle.minimum.enabled=true; prefer_by_default.metrics_enabled=true
ES|QL (both): FIELD_EXTRACT(attrs,"messaging.system") -> [[2,kafka],[1,airflow]]; attrs.messaging.system -> 400 Unknown column
apply: 39 migrations on 9.6.0 and on 9.5.5, doctor ready=true on 9.6.0
```
