# Publication path prerequisites (v1.0.0)

Every secret, variable, environment, permission and tool the publication path needs. `tests/workflows/test_publish_path_audit.py`
fails when a workflow in the path references a `secrets.*` or `vars.*` name that is not listed here, so this file and the
workflows cannot drift apart.

## Required repository secrets

None. The only secret reference in the publication path is the automatic `secrets.GITHUB_TOKEN` (and `github.token`).
`DATAOBS_SMOKE_VALUES` and `DATAOBS_UPGRADE_VALUES` are no longer read by any workflow: they were consumed as values *file
paths* by `kind_smoke_test.sh` and `helm_upgrade_test.sh`, which a secret cannot be.

## Required repository variables

None.

## Environments (all exist with required reviewers and a branch policy)

| Environment | Used by | Purpose |
| --- | --- | --- |
| `release-candidate` | `team-0-first-supported-platform-release-v1.yml` `build-stage-sign` | approval before staging, signing |
| `beta-release` | `beta-1-release-candidate.yml` `publish` | approval gate for a non-dry candidate. No registry access. |
| `production-release` | `team-0-release-candidate.yml` `publish-sign-verify` | not used by v1.0.0 (see step 6); refuses on a SHA with producer runs |

## Sequence and what each step needs

| Step | Workflow / job | Permissions | Tools installed in-job |
| --- | --- | --- | --- |
| 1. Staged, signed digests plus hosted install/upgrade/restart/rollback evidence | `team-0-first-supported-platform-release-v1.yml` | `packages: write`, `id-token: write` (build-stage-sign only) | cosign, helm, kind, docker |
| 1b. Upgrade certification (patch releases; manual producer outside the authorization contract) | `team-0-upgrade-certification-v1.yml` | `contents: read`, `actions: read`, `packages: read` (upgrade job only); no `packages: write`, no `id-token`, no environment | cosign, helm, kind, docker |
| 2. Security evidence | `team-0-security-compliance-evidence-v1.yml` | `contents: read` | python |
| 3. Non-dry candidate and authorization | `beta-1-release-candidate.yml` `certify`, `assemble-candidate` | `contents: read`, `actions: read` | python, helm, pnpm |
| 4. Approval | `beta-1-release-candidate.yml` `publish` (`beta-release`) | `contents: read` | none |
| 5. Tag `v*.*.*` | `release.yml` `certification-gate`, `promote`, `release-manifest` | `contents: write`, `packages: write`, `id-token: write`, `actions: read` | gh, cosign (`sigstore/cosign-installer`), docker buildx, python |
| 6. Helm chart | Promoted by step 5 (`release.yml` copies the staged signed chart digest). `team-0-release-candidate.yml` is not part of the v1.0.0 path: its non-dry run refuses when the SHA already has qualifying producer runs. | n/a | n/a |

The staged digests a successful supported-platform run emits are retained in `ghcr.io/<owner>/dataobs-staging/*`
because step 5 verifies and copies exactly those digests. Only runs that did not emit evidence delete their own staging
versions. Pruning staging versions after a release is a manual, owner-approved action.

## Owner prerequisites that cannot be created from the repository

* Owner action (O1): GHCR packages `dataobs-api`, `dataobs-console`, `dataobs-quality-worker`, `dataobs-pathway-worker`,
  `dataobs-kafka-observer` and the chart package `charts/dataobs` must grant this repository Actions Write (package
  settings, "Manage Actions access", role Write), or must not exist yet (the first push then creates them linked to the
  repository). Otherwise the first `cosign copy` in `release.yml` fails with 403 for a package that already exists
  without that link. No code change.
* Owner action (O2, before the first upgrade certification run): the same six private packages must also grant this
  repository Actions at least Read, because `team-0-upgrade-certification-v1.yml` pulls the released chart and images with
  `GITHUB_TOKEN` (`packages: read`). The run fails closed with a registry error when it cannot read them. No new secret.
* The repository must keep Actions allowed to create and approve nothing beyond the default read-only token; each job
  above declares the permissions it needs.
