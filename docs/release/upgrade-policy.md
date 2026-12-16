# Upgrade policy
`upgrade-policy.yaml` is authoritative. The file in a release commit is the **pre-evidence state**: DataObs has no supported predecessor (`supported_predecessor: null`, `status: no_supported_predecessor`) and no path is labelled supported. Future N-1 certification is a requirement, not current evidence. Readiness fails closed on absent platform, migration, backup/restore, known-issue, configuration, rollback, or exact-SHA evidence.

## How a predecessor becomes supported
A predecessor is recorded only by `scripts/release/record_upgrade_predecessor.py`, from a run id: it fetches the run through the GitHub API, requires a successful `workflow_dispatch` run of the workflow for the target SHA in this repository, and downloads the evidence itself. Caller-supplied JSON files are not accepted. The run is a hosted run of `team-0-upgrade-certification-v1.yml` (artifacts `upgrade-certification.json` and `upgrade-verification.json` in `team-0-upgrade-certification-v1-evidence`). That workflow installs the released packages pinned in `docs/release/upgrade-sources/` by digest, upgrades in place to the signed staged candidate, and checks data retention, migrations, health, authentication and tenant isolation, then rolls back and re-upgrades. The recorder refuses unless:

* the evidence is a hosted `pass` of a `workflow_dispatch` run, independently verified, with no local markers;
* the verification file matches the digest recorded in the evidence and is bound to the same SHA and runs;
* the source (version, commit, release-asset sha256, image and chart digests) equals the pinned file;
* migrations are unchanged and the seeded object was retained and stayed tenant-isolated;
* the target SHA is an ancestor of `HEAD`.

It rewrites only `current_evidence`, one certified path row, `previous_dataobs` in `compatibility-matrix.yaml` and, when a release record already exists for the target version, that profile's `upgrade_source` and `rollback_policy` in `supported-platform-matrix.yaml`. `validate_compatibility_policy.py` rejects a predecessor claim without that evidence block (`predecessor claim without hosted upgrade evidence`) or one that does not match the pinned file (`predecessor claim does not match pinned source`). The evidence is bound to the release SHA, so the claim is recorded in a post-release docs change and never in the release commit itself.

The run is a manual producer outside the release authorization contract (`docs/release/team-0-release-process.md`). A passing run is evidence for that exact pair on the certified topology (Kind, external Elasticsearch, `ephemeral-ci`); it is not a general support claim for other versions, topologies or production-scale data. The rollback classification covers Kubernetes resources only; Elasticsearch migrations are not reversed.
