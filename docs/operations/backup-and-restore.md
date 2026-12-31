# Backup and restore

## Beta contract

Elasticsearch snapshot/restore is the authoritative backup mechanism for DataObs durable state. The Team 0 scripts include `dataobs-*` indices (including migration state) and `logs-dataobs.*` append-only streams and exclude cluster-global state. External provider state, OIDC configuration/secrets, Kubernetes Secrets, transient memory, container filesystems and third-party systems are not backed up.

Operators must provision a snapshot repository supported by their Elasticsearch deployment. The filesystem repository option is test/CI-only and requires `path.repo`; production should use an administrator-managed object-store repository. Credentials are supplied through Elasticsearch configuration/environment and are never command arguments or repository files.

Required privileges include cluster monitor, snapshot create/status/restore, repository management when the script creates the test repository, and read/restore access to the selected DataObs resources. Least-privilege repository creation should be separated from routine snapshot execution in hosted environments.

## Ordering

1. Quiesce or fence writers and record the exact terminal migration.
2. Run `backup_dataobs.py`; it checks connectivity and the dynamically resolved executable terminal migration, registers the optional test repository, waits for the named snapshot, and scans the in-scope documents for secrets, writes a manifest of the exact indices (`--manifest`) and emits a redaction-safe report.
3. Test restores only in an isolated recovery cluster. A restore refuses to replace existing targets unless you pass `--allow-overwrite <snapshot-id>` (see Restore guards).
4. Run `restore_dataobs.py`, then **always run the migration job (`python -m packages.elastic_store.cli apply`)**, even when the restoring binary has the same terminal migration. Snapshots exclude global state, so index templates, component templates and ILM policies are not restored; `apply` re-puts them for every ledgered migration (idempotent, in migration order) and also applies any newer migrations. Readiness (`/readyz`) stays 503 until this has run. Transforms and rollovers of already-applied migrations are not re-run. Known limitation: transforms (cluster state) of already-applied migrations are not recreated by a restore; re-create them operator-side if needed.
5. Verify document counts and deterministic tenant fixtures, cross-tenant denial, append-only streams, current projections, aliases/transforms, and application reads before reopening writers.

Restore must never downgrade mappings or edit a released migration. A snapshot newer than the running binary's supported terminal migration must not be opened.

## Limitations

The scripts verify snapshot/shard completion and terminal migration; the hosted workflow must additionally seed two tenants and verify isolation, append-only streams and projections after destructive restore. Until that retained exact-commit report exists, backup/restore is **implemented, locally validated where tests pass, and pending hosted validation**. RPO and RTO are unvalidated and no production recovery objective is claimed.

## Backup scope, manifest and secret scan
`backup_dataobs.py` snapshots only the registered DataObs resources (`snapshot_resources()`); it refuses to run if a registered name looks secret-bearing (secret, credential, token, password, api key, private key, keystore). Before the snapshot it reads every in-scope document and byte-matches it against the known secret values in `--secrets-file` (or `DATAOBS_SCAN_SECRETS_FILE`, one value per line, values of 8 or more bytes) and against built-in patterns (private key blocks, AWS access key ids, GitHub and Slack tokens). The manifest is scanned the same way after the snapshot.

`redaction_status` in the report is measured: `fail` when anything matched (no snapshot is created for a document match; the report lists artefact names and counts, never values), `unknown` when the scan was skipped (`--no-document-scan`), capped (`--max-scan-documents`) or covered nothing, otherwise `pass`. `redaction_scan.secret_values_checked` states how many known values were checked; a `pass` with 0 known values only means no built-in pattern matched. The exit code is non-zero when the status is `fail`. The manifest (`--manifest`) lists the requested resources, the exact snapshot indices and the data streams.

## Restore guards
`restore_dataobs.py` takes an optional explicit list of names (`--indices a b c`). It rejects, with exit code 2 and no change to the cluster:
- `*`, `?`, `_all`, comma-joined or whitespace-containing selections (`WILDCARD_SELECTION_REJECTED`) and non-plain names (`SELECTION_NOT_EXPLICIT`);
- names that are not registered DataObs resources (`SELECTION_NOT_REGISTERED`) or are absent from the snapshot (`SELECTION_NOT_IN_SNAPSHOT`);
- any restore that would replace an existing index or data stream (`DESTRUCTIVE_RESTORE_REFUSED`).

Without `--indices` the selection is the snapshot's own concrete indices and data streams, which must all be registered resources. To replace existing targets deliberately, pass `--allow-overwrite <snapshot-id>`; the id must equal `--snapshot` (`OVERWRITE_FLAG_MISMATCH` otherwise). The existing selected targets are then deleted and restored from the snapshot, and the report records `overwrite: {allowed, snapshot, replaced}`. Prefer restoring into an isolated recovery cluster; use the flag only after fencing writers.
