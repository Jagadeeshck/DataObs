# feat(release): stage, sign and verify platform images by digest (Team 0, PR3)

**Team owner:** Team 0. **Branch:** `team-0/platform-stage-sign` (base origin/main 8b2fc49). Independent of PR1/PR2.

## Files
- `.github/workflows/team-0-first-supported-platform-release-v1.yml` (rewritten front half)
- `scripts/platform_certification/{__init__,supply_chain}.py` (new)
- `tests/release/test_platform_supply_chain.py` (new)

## Root cause / contract
The workflow read committed `evidence/` history, evaluated historical gates, ended in `exit 1`, and uploaded a committed NO_GO file. Now: `workflow_dispatch` only (`target_sha`, `candidate_version`), jobs `identity` (kept SHA/terminal-migration/immutability/metadata checks) -> `build-scan` (7 images, same matrix as beta-1 `build-scan`; SBOM and Trivy, CRITICAL fails, no registry permission or login) -> `build-stage-sign` (environment `release-candidate`; push to `ghcr.io/jagadeeshck/dataobs-staging/<component>` and chart OCI, cosign keyless sign, SBOM and provenance attestations, verify with `--certificate-identity` = this workflow ref and issuer `https://token.actions.githubusercontent.com`; writes `supply-chain.json`) -> `cleanup` (always; deletes only versions tagged `run-<id>-<attempt>` or whose digests this run produced).
`supply-chain.json` status is `pass` only when all 7 components and the chart have digests, clean scans, and verified signatures/attestations. `decide`, the evidence audit and the placeholder were removed. This workflow does not yet emit `supported-platform.json` (later PRs); it is not a platform pass.

## Tests
- `pytest tests/release tests/workflows`: 319 passed, 3 failed. The 3 failures (`test_resolve_ci_base.py`) also fail on the untouched main tree (local git "ambiguous HEAD" environment issue); unrelated.
- New tests: 22 pass. `ruff`, `black -l 120` clean.
- `helm lint helm/dataobs --kube-version 1.30.0` and `chart_assertions.sh` pass. `validate_workflow_security.py` pass.
- local_ci identity job could not run: local runner image lacks Python 3.13 (`UNSUPPORTED`). Identity commands were run directly instead and passed.
- No mandatory test skipped. Hosted run not yet performed.

## Shared-path impact
`.github/workflows/` (Team 0). Review: Team 0 only. `select_producer_evidence.py` unchanged; artifact `team-0-first-supported-platform-release-v1-evidence` is no longer produced until the emit PR, so the candidate selector fails closed meanwhile.

## Merge order
Independent of PR1/PR2. Before PR4+ (install/certify/emit build on this).

## Hosted validation (requires `release-candidate` approval)
`gh workflow run team-0-first-supported-platform-release-v1.yml --ref team-0/platform-stage-sign -f target_sha=<branch head sha> -f candidate_version=1.0.0-rc.1`

## Shared images: numeric non-root user (Team 0 review required)

`Dockerfile.api`, `Dockerfile.quality`, `Dockerfile.scanner`, `Dockerfile.pathway-worker` and `Dockerfile.kafka-observer`
ran as `USER dataobs`. Under the production chart (`runAsNonRoot: true`) the kubelet refuses them with
"container has runAsNonRoot and image has non-numeric user (dataobs)". They now create `dataobs` with uid/gid 10001 (the
id `Dockerfile.monitor-runtime` already uses) and set `USER 10001:10001`. The console image already runs as `101`.
`runAsNonRoot` is unchanged; the chart does not set `runAsUser`/`runAsGroup`/`fsGroup`, so each image's numeric user
applies. `tests/release/test_platform_image_users.py` requires a numeric, non-root final `USER` in all 7 production
Dockerfiles. These are shared images, so every image digest changes.
