---
claims_reviewed: moved
---

# Certification and the local pipeline runner

How DataObs is certified for release, and how to reproduce that certification <!-- claim: negated-or-quoted -->
locally against a real Elasticsearch 9.5.7 stack.

## Why real-stack certification matters

DataObs's unit suites run against in-memory repositories. Several real,
release-blocking defects are invisible to them and only appear against a live
Elasticsearch 9.5.7 stack — for example:

- ES 9.x disallows fielddata on the `_id` field, so any list/search sorting on
  `{"_id": …}` returns a 500 (was pervasive across domain repositories).
- `dynamic: strict` index templates reject documents whose writer adds fields the
  mapping does not declare (e.g. the OpenLineage ingest/projection path).
- A production Console nginx route can 301-redirect to the internal container port
  on a deep-link, breaking a route that "works" in unit tests.

The lesson: **a green unit suite is necessary but not sufficient.** Certification
runs the product against the real stack it ships on.

## The two layers of evidence

### 1. Local certification (engineering signal)

Run on a developer machine via the local pipeline runner (below). This is how you
*find and fix* real-stack defects quickly. It is strong engineering evidence, but
it is **not** release evidence — it is self-run and unverified.

### 2. Hosted exact-SHA certification (release evidence of record)

The authoritative gate ledger
[`docs/release/team-0-release-gates-v1.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/team-0-release-gates-v1.yaml)
defines **29 mandatory Team 0 gates**. Every gate's `evidence_source` is a
*retained exact-SHA hosted/candidate artifact*, accepted by an independent
verifier. A gate with no such artifact is `PENDING`
(`reason_code: EXACT_SHA_VERIFIED_EVIDENCE_MISSING`) — never PASS.

Gate categories include: source/migration integrity, build, tests, Helm,
Kubernetes, Elasticsearch, authentication, authorization, tenancy, scale, HA,
dependency-resilience, backup, restore, upgrade, rollback, DR, browser, security,
SBOM, vulnerabilities, licensing, provenance, signing, artifact-verification,
candidate-installation, operational-supportability, and version-upgrade
compatibility.

**Rules that are never bypassed:**

- No gate is marked PASS from a local run; evidence must be hosted and tied to the
  frozen candidate SHA.
- Each merge invalidates prior SHA-based evidence — gates are produced on one
  frozen SHA after the last merge.
- No skipped mandatory test counts as a pass. No manual PASS. No publish without
  the independent verifier + protected release-authority GO.

## The local pipeline runner

`scripts/ci/run_local_pipeline.sh` is a thin wrapper over the existing
certification harness (`scripts/certification/compose.sh`, the
`tests/certification/*` suites, and the per-profile environment from
`.github/workflows/ci.yml`). It is not a competing CI mechanism; it makes the
documented hosted steps runnable locally and always rebuilds images from the
current working tree so a stale container can never produce a misleading result.

### Prerequisites

- Docker Desktop running (`docker info` must succeed), ≥ 8 GB allocated.
- `kind` and `helm` installed (`brew install kind helm`) for the deployment gate.
- The repository virtualenv at `.venv` (the runner activates it so the bare
  `python` the harness scripts call resolves).

### Commands

| Command | What it does |
|---|---|
| `scripts/ci/run_local_pipeline.sh fast` | ruff + black + mypy + unit tests (no Docker) |
| `scripts/ci/run_local_pipeline.sh cert <profile>` | Live-stack certification for one profile |
| `scripts/ci/run_local_pipeline.sh cert all` | All backend profiles in order |
| `scripts/ci/run_local_pipeline.sh up <profile>` | Bring a profile stack up and leave it running |
| `scripts/ci/run_local_pipeline.sh down` | Tear every certification stack down (`-v`) |

Backend profiles mirror the `ci.yml` certification jobs:
`migrations | postgres | kafka | product | security`. Each maps to the same
`tests/certification/test_*.py` the hosted job runs.

### Env knobs

- `KEEP_UP=1` — after `cert`, leave the stack running (default: tear down).
- `NO_BUILD=1` — skip the image rebuild. Only when source is unchanged; a stale
  image silently tests old code.
- `PYTEST_ARGS=...` — extra args passed to pytest.

### Deployment gate (Kubernetes)

The Helm-on-Kubernetes gate runs via the packaging scripts
(`scripts/deployment/prepare_gate0_kind.sh`, `kind_smoke_test.sh`,
`helm_upgrade_test.sh`) on a local Kind cluster: build + push API/Console images,
install the chart against a real Elasticsearch 9.5.7, run the smoke, then a
rolling upgrade and rollback. See
[`.github/workflows/beta-deployment-packaging.yml`](https://github.com/Jagadeeshck/DataObs/blob/main/.github/workflows/beta-deployment-packaging.yml)
for the canonical flow.

### Browser gate

`scripts/certification/run_browser.sh` brings up the Console on `:18080`, waits
for Console `/healthz` and the Console→API proxy, then runs
`pnpm playwright test --config=playwright.certification.config.ts`
(Chromium / Firefox / WebKit + journeys). On a host where the managed Playwright
browser download is unavailable, Chromium can be run via system Chrome for a local
signal; the full three-engine certification is a hosted CI step.

### Trustworthy runs

- Prefer a fresh run (omit `NO_BUILD`) so the stack is pristine and the image
  matches the current tree. A long-lived, mutated Elasticsearch instance can
  accumulate state that produces misleading assertion results.
- Do not run opt-in real-ES integration tests against a cert stack you intend to
  keep — they recreate indices and can break the migration baseline.

### Ports (when a stack is up)

- Elasticsearch `http://127.0.0.1:19200`
- API `http://127.0.0.1:18000` — auth header `Authorization: Bearer <token>`,
  plus `X-DataObs-Tenant` and `X-DataObs-Environment`
- Console / Kibana (browser profile) `http://127.0.0.1:18080`
- Kafka Connect / Schema Registry (kafka profile) `:18083` / `:18081`

## Reading a certification result honestly

- A profile passes only when its live assertions pass against the real stack — not
  when the unit suite is green.
- The deployment runtime working (pods Running, migrations Complete, `/readyz`
  responding) does not mean the gate passed; the gate's own assertions and
  retained evidence must pass too.
- Local green moves a blocker from "open" to "source-fixed"; it becomes
  release-countable only after the hosted exact-SHA producer runs and the
  independent verifier accepts the artifact.

## Running `ci.yml` itself locally (`ci`)
`scripts/ci/run_local_pipeline.sh ci [job...] [flags]` runs the real steps of
`.github/workflows/ci.yml` (via `scripts/ci/local_ci.py`) job by job. Each job gets a
fresh runner container (`scripts/ci/local-runner/Dockerfile`, hosted toolchain) and a
fresh git worktree of one exact commit. Unmodelled workflow features fail closed.

| Invocation | Meaning |
| --- | --- |
| `ci --working-tree` | All jobs on HEAD plus tracked uncommitted changes |
| `ci --sha <sha>` | All jobs on one exact commit |
| `ci <job>` | One job plus the jobs it needs |
| `ci --no-needs <job>` | One job only; `needs` assumed green |
| `ci --cold-cache ...` | Prune the Docker build cache first (hosted parity for image scans) |
| `ci --list` / `ci --help` | List jobs / show usage |

- Results land in `.local-ci/<run>/` (logs, artifacts, `summary.json`).
- Results are **local evidence only**: `GITHUB_ACTIONS` is not set, run IDs are
  `local-*`, and they never substitute for hosted exact-SHA certification.
- Stop other DataObs stacks first (`scripts/ci/run_local_pipeline.sh down`); jobs start
  their own compose projects and remove them afterwards.
- Run it before every push.


## Running every workflow locally (`all`, `coverage`)

`scripts/ci/run_local_pipeline.sh all [--sha X | --working-tree]` runs every runnable workflow under
`.github/workflows/` in local Docker, sequentially, through `scripts/ci/local_ci.py`, and writes one
combined summary to `.local-ci/all-<stamp>/summary.{json,md}` (per workflow and per job). Use `all --dry-run`
to see the classification and chosen event without starting Docker, `--only/--skip <file.yml>` to narrow it,
and `ci --workflow .github/workflows/<file>.yml [job...]` to run one workflow.
`scripts/ci/run_local_pipeline.sh coverage [--json]` prints the classification.

| Outcome | Meaning |
| --- | --- |
| runnable | Every job, step, action, expression and called workflow is modelled and runs as written. |
| hosted-only | Publishes, signs, releases or needs repository secrets: `release.yml` (registry push, signing, GitHub release), `team-0-release-candidate.yml` (registry login, cosign, `GITHUB_TOKEN`), `beta-1-release-candidate.yml` (registry publish, secrets). Listed with the reason; never executed. |
| blocked | Something is not modelled. Must be zero (`coverage` exits 1 otherwise). |

Extra statuses in the `all` summary: `callee-only` (a `workflow_call` file, run inside its callers),
`needs-input` (a `workflow_dispatch` workflow with a required input that has no default; pass `--input name=value`),
and `not-run` (host ports stayed busy). The event is `pull_request` if the workflow has it, else `push`, else
`workflow_dispatch` (inputs are declared defaults, `target_sha`, then `--input`).

What the runner models beyond plain jobs:

- Local reusable workflows (`uses: ./.github/workflows/x.yml` with `with:`, defaults, `secrets: inherit` only because no callee reads a secret). Called workflow outputs are not modelled.
- `strategy.matrix` (`include`, `exclude`, `fromJSON`, `fail-fast`); instances run one after another, `max-parallel` is ignored.
- `environment:` has no local meaning (no reviewers, secrets or variables); a job that reads `secrets.*` fails closed.
- `helm/kind-action` (Kind cluster in Docker; Kind jobs need the free `127.0.0.1:5001` registry port) and `anchore/sbom-action` (syft).
- Hosted-only actions (`docker/login-action`, `docker/build-push-action`, `docker/metadata-action`, `sigstore/cosign-installer`, `softprops/action-gh-release`, `actions/github-script`) are refused even in a copied workflow. Nothing is pushed, signed, released or sent to GitHub.

If another local run holds host ports, `local_ci.py` exits 75 and `all` waits and retries; never pass
`--allow-busy-ports` for compose or Kind jobs. All results are local evidence only (`GITHUB_ACTIONS` unset,
`DATAOBS_LOCAL_CI=1`) and cannot certify a release.

## Local platform mode (non-evidence)

`python3 scripts/ci/local_ci.py --workflow .github/workflows/team-0-first-supported-platform-release-v1.yml --event workflow_dispatch --sha <sha> --input target_sha=<sha> --input candidate_version=1.0.0-rc.1 --local-platform`

Replaces GHCR with a throwaway local registry and keyless cosign with a throwaway key pair (created outside the repo, deleted at the end). The `cleanup` job is reported `skipped`. Every uploaded artifact gets `LOCAL-NON-EVIDENCE.json`; `supported-platform.json` is rewritten to `evidence_class: local_docker`, `hosted_product_validation: false`. `scripts/release/local_evidence.py` makes the supported-platform loader, capability gate and release authorization reject such output. Not release evidence.
