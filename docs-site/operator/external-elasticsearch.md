# External Elasticsearch

DataObs uses an externally managed Elasticsearch. The chart never deploys it. The version in the release evidence is `9.5.7`; compatibility with other versions is not certified. Elasticsearch 8.x is marked incompatible and no other version is listed in `docs/release/compatibility-matrix.yaml`. <!-- claim: negated-or-quoted -->

## Requirements

- TLS with certificate verification enabled, and authentication (`ELASTICSEARCH_API_KEY` or username and password). Weak default passwords are rejected in production.
- `ELASTICSEARCH_URL` set. The in-memory store backend is rejected in production.
- Runtime identity with least privilege. The migration identity additionally manages templates, indices and data streams, aliases and mappings (chart README).
- `DATAOBS_TENANT_ID` set explicitly, not `default`, in production.

See [`docs/production/configuration.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/configuration.md) for the full production startup requirements.

## Migrations

Migrations are forward-only and immutable. The registry runs from `0001_product_foundation` to `0043_lineage_impact_evaluation_mapping_fields`. The Helm hook applies them before workloads change. From the CLI (`docs/operations/elasticsearch-migrations.md`):

```sh
dataobs elastic plan
dataobs elastic apply
dataobs elastic status
```

Rolling back a migration removes the migration record and leaves indices and templates in place for human snapshot validation. Corrections to a released migration need a new additive migration. `helm rollback` never reverses Elasticsearch schema changes.

## Backups

Take an Elasticsearch backup before every upgrade. Backup and restore runbooks are in the repository under `docs/operations/` and will be summarized in a later page of this guide. Evidence is a bounded restore drill only, with no RPO or RTO claim.
