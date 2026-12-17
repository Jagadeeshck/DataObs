---
claims_reviewed: moved
---

# Release candidate — DataObs v1.0.0-rc.1

!!! info "Historical record"
    This page is the original release-candidate guide (rc.1), kept for history. DataObs v1.0.0 has since been released: the GitHub release `v1.0.0` recorded decision `GO` for commit `d3e7ed4935b549e91957e793ca776e059bbc1f60` (see `docs/release/supported-platform-matrix.yaml`). The candidate SHA, status text, migration counts and Elasticsearch 9.5.5 local-run notes below describe rc.1 at the time of writing and are not the current release state. For the current platform profile and limits see [Supported platform profile](prerequisites-and-profile.md).


A reviewer/operator guide to the current release candidate: what it is, its exact
provenance, the honest certification status, scope and exclusions, and how to
install and verify it.

> **Status is not GO.** This page describes a *candidate*. The release decision of
> record is the machine-generated
> [`docs/release/current-production-readiness.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/current-production-readiness.md)
> and the gate ledger
> [`docs/release/team-0-release-gates-v1.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/team-0-release-gates-v1.yaml).
> At the time of writing both reflect **NO_GO / no supported platform** pending
> hosted exact-SHA gate evidence and a protected release-authority GO. Do not
> treat anything here as a supported-release claim.

## Provenance

| Field | Value |
|---|---|
| Candidate version | `1.0.0-rc.1` |
| Frozen candidate SHA | `d1cad175e5d6b2cb662530f781ba4ea13f64a271` |
| Elasticsearch / Kibana | 9.5.7 |
| Python ES client | `elasticsearch[async]==9.5.0` |
| DataObs API / Console | 1.0.0 |
| Terminal migration | `0036_openlineage_strict_mapping_fields` (36 migrations, additive) |

The candidate is frozen: no merges land after freeze, because each merge
invalidates exact-SHA gate evidence.

## Certification status (honest)

Two layers of evidence exist — see
[Certification and the local pipeline runner](certification-and-local-pipeline.md).

**Local certification — DONE (engineering signal, not release evidence):**

- All 5 backend profiles passed on a real Elasticsearch 9.5.5 stack (historical local run; v1.0.0 targets 9.5.7):
  `migrations`, `postgres`, `kafka`, `product`, `security`.
- Kubernetes deployment gate passes on a local Kind cluster: Helm install →
  migration Job Complete → readiness → rolling upgrade → rollback, evidence
  envelope verified.
- Console browser certification passes on Chromium, including the Asset Catalog
  deep-link journey. (Firefox/WebKit are a hosted-CI step; local evidence is
  Chromium-only.)
- Migration immutability holds: the 36 migrations are additive; `0001`–`0035`
  are unchanged.

**Hosted exact-SHA certification — IN PROGRESS / PENDING (release evidence of record):**

- The 29 mandatory gates in the ledger require retained hosted artifacts on the
  frozen SHA, accepted by the independent verifier. These are produced by the
  hosted CI certification suite + the Beta-1 release-candidate orchestration.
- Previously unexercised at this depth: scale, HA, DR, dependency-resilience,
  vulnerabilities, licensing, SBOM, provenance, signing, artifact-verification,
  operational-supportability, version-upgrade compatibility.
- The protected release authority has not returned GO.

**Bottom line:** the engineering blockers found by real-stack certification have
been fixed and merged; the candidate is far stronger than earlier checkpoints. It
becomes a *supported* release only once the hosted gate suite is green on the
frozen SHA, the independent verifier accepts the evidence, and the release
authority returns GO.

## First-release scope (candidate)

Intended supported core — each included only to the extent its hosted exact-SHA
gate passes on the frozen SHA:

- Secure, tenant-scoped platform and Console on Elasticsearch 9.5.7
- Elasticsearch migrations (first apply + idempotent repeat)
- OpenTelemetry ingestion and the quality → finding → deduplicated incident path
- Data Quality monitoring; Jobs / Runs / OpenLineage; dataset and column lineage
- Kafka Stream 360 and Pathway Intelligence
- Data Products and reliability evidence
- Incident investigation with approval-bound notification outcomes
- Helm-on-Kubernetes deployment (plus Docker Compose MVP for local)

## Explicit exclusions (experimental / roadmap — no supported claim)

- Provider collectors beyond those with a packaged runtime and hosted evidence
  (e.g. BigQuery, Databricks, Oracle, MariaDB, Presto/Trino remain experimental).
- FinOps & Cost, Business, and AI/Agent observability pillars.
- Firefox/WebKit Console support until the hosted three-engine browser cert passes.
- Any capability lacking a retained exact-SHA hosted artifact.
- See also the release-authored
  [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) (authored against the prior
  evaluation; topology/HA/DR/supply-chain gaps still apply until their gates pass).

## Install and verify locally

The quickest supported local path is the MVP Docker Compose stack. Follow
[`RELEASE.md`](https://github.com/Jagadeeshck/DataObs/blob/main/RELEASE.md) for the authoritative steps. In summary:

```sh
cp .env.mvp.example .env.mvp
# set ELASTIC_PASSWORD, DATAOBS_API_TOKEN; ELASTICSEARCH_VERSION=9.5.7; DATAOBS_VERSION=1.0.0
docker compose --env-file .env.mvp -f docker-compose.mvp.yml up --build
```

Services come up as: Elasticsearch 9.5.7 → migrations (apply then exit) →
demo-seed → API (`:8080`) → Console (`:3000`). Verify:

```sh
curl http://localhost:8080/health      # API liveness
open http://localhost:3000             # Console (proxies /api to the API)
```

> Note: `RELEASE.md` prose currently says "23 immutable migrations"; the actual
> registry terminal is `0036` with 36 migrations. The behavior is correct (the
> bootstrap applies the full ordered registry); the prose count is stale and is
> tracked for a docs correction.

To reproduce certification locally against a real stack, use the
[local pipeline runner](certification-and-local-pipeline.md).

## Known defects found and fixed in this candidate (highlights)

Real-stack certification found and fixed defects that unit-green `main` hid,
including:

- A systemic ES 9.x `_id`-fielddata sort 500 across incident, data-product,
  monitoring, Kafka, pathway, product-query and data-SLO repositories.
- Broken stream/run list routes under real authentication (a frozen `Principal`
  dataclass queried like a dict).
- Stream list queries sorting on non-existent `.keyword` sub-fields.
- The OpenLineage ingest→projection pipeline rejected by strict mappings
  (resolved with additive migration `0036`).
- A Console nginx deep-link to `/assets` redirecting to the internal port.

All were fixed on the frozen SHA with no gate weakening and no masking.
