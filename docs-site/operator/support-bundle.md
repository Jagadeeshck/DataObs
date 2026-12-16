---
ledger: [platform.self_observability]
---
# Support bundle
The support bundle utility prepares a redacted summary for support. It never uploads anything.

## Evidence status
--8<-- "docs-site/generated/capability-platform.self_observability.md"

The supportability contract lists the support bundle as `partial` (`scripts/operations/collect_support_bundle.py`).

## Use
1. Run `python scripts/operations/collect_support_bundle.py INPUT OUTPUT --dry-run` first.
2. The utility accepts only known JSON summaries, rejects unsafe or oversized input, recursively redacts sensitive keys and emits checksums and a report.
3. Verify the output locally, transfer it only through an approved channel and retain access records.

Never add Secrets, ConfigMaps, environment dumps, logs, documents, request bodies or query text. Source: [`support-bundle.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/support-bundle.md).

## Evidence gaps
Redaction coverage for inputs beyond the known JSON summaries is not described: unverified.
