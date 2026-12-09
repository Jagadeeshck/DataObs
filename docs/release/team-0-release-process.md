# Team 0 production release authority v1

## Contract and rename

**Team 0 — Platform, Security and Release** is the canonical active identity. The Beta 1 schema remains `1.0`; `compatibility_aliases` in the certification manifest is the only permitted Team 6 name mapping. A canonical and legacy upload is ambiguous unless the mapping permits coexistence and their decoded evidence envelopes are byte-identical. Historical audits retain Team 6 facts.

## Exact-SHA process

1. Dispatch `team-0-release-candidate.yml` with a 40-character SHA, SemVer candidate, audited base SHA, bounded retention and timeout.
2. The read-only job verifies target/base/main ancestry, migrations, generated files, boundaries, ledger, metadata, manifest, Team 0 naming and merge markers.
3. Required producers come only from the manifest. `dispatch_beta_certification.py` records dispatch/run/attempt/timestamps/conclusion/artifacts, polls with three-attempt API retries, and cancels known runs on timeout.
4. Exact-SHA envelopes are downloaded with archive size/path limits and rejected for wrong repository, workflow, SHA, migration, schema, category, run or attempt, duplicates, ambiguity, expiration and failed/pending status.
5. Independent verification generates `release-decision.json`; status prose is downstream output and cannot override evidence.
6. Only a non-dry-run, fully passing candidate can enter the protected `production-release` environment. That job alone receives package/content writes and OIDC.

## Publication and supply chain

Build, lint, render, SBOM, provenance and critical-vulnerability enforcement precede authentication. Images and charts use immutable digests. The protected job publishes Helm OCI, keylessly signs and attests the digest, then verifies the signature and provenance identity. The existing image matrix follows the same scan-before-login boundary. Dry run never reaches registry login, signing, tags, releases or environments.

## Image authorization for v1.0.0 (Option A, decided for the first release)
`release.yml` (tag push `v*.*.*`) is the only image publisher. It is authorized by `beta-1-release-candidate.yml`, which accepts `X.Y.Z-beta.N` and `X.Y.Z-rc.N` candidates and uploads `dataobs-release-authorization` recording `candidate_version` and `dry_run`.
- `release.yml` downloads the authorization of every successful run of that workflow at the tag SHA and requires exactly one qualifying authorization (`verify_release_authorization.py select`). Zero or more than one is a failure.
- A qualifying authorization has `dry_run` exactly `false` (a missing or non-boolean field is rejected), the tag SHA, repository, run id, current terminal migration, security PASS, certification PASS and a supported platform.
- Capability gate: the authorization embeds `capability_gate`, written only from a passing `capability-evidence-report.json` for the same target SHA (`capability_gate_binding`). A missing, failed or other-SHA report rejects authorization. The certify job's envelope covers security, release, backup, restore and tenant-isolation derived from run results; it does not claim a `certification` category, and the exact-commit capability gate (hosted runs/artifacts, needs `GH_TOKEN`) is the authority for live-stack evidence. That gate cannot pass in a local Docker run.
- Tag binding: `vX.Y.Z` requires a candidate `X.Y.Z-rc.N`; `vX.Y.Z-rc.N` and `vX.Y.Z-beta.N` require exactly that candidate. A beta candidate never authorizes a GA or rc tag, and a dry run never authorizes anything.
- Sequence for v1.0.0: run `beta-1-release-candidate.yml` with `candidate_version=1.0.0-rc.N`, `dry_run=false` (human approval through the `beta-release` environment), then push `v1.0.0`. Image build, SBOM and critical-vulnerability scan still precede registry login in `release.yml`.
- `team-0-release-candidate.yml` remains the chart certifier/publisher with the protected `production-release` environment.
- Known limitation kept for v1.0.0: the non-dry-run candidate publish job and `release.yml` both push images. Follow-up after 1.0 (Option B): make `team-0-release-candidate.yml` the single authority that emits the authorization and remove image publication from the candidate workflow.
## Current truth

Implementation and local static tests are distinct from hosted certification. No hosted exact-SHA producer bundle, secured Elasticsearch/OIDC run, destructive recovery run, registry digest, signature or measured operation evidence is retained for this change. The decision is therefore **NO_GO**. Embedded Elasticsearch, an embedded identity provider, Collection Manager, demos and POCs remain excluded.
