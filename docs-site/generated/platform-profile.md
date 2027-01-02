<!-- Generated from the machine-readable capability ledger. Do not edit manually. -->


Source: `docs/release/supported-platform-matrix.yaml`.

Profiles listed as unvalidated: 0.

### Profile `ephemeral-ci`

| Field | Value |
|---|---|
| `dataobs_version` | 1.0.3 |
| `kubernetes_version` | 1.30 (single-node Kind with Calico) |
| `helm_version` | 4.3.x (azure/setup-helm@v4, not version-pinned; v4.3.3 observed) |
| `elasticsearch_version` | 9.5.7 |
| `keycloak_version` | 26.0.7 |
| `oidc_profile` | Authorization Code + PKCE S256; Keycloak test realm only |
| `installation_topology` | Kind; external TLS/authenticated Elasticsearch and Keycloak |
| `ha_profile` | non-ha |
| `capacity_profile` | small |
| `tenant_isolation_profile` | adversarial multi-tenant phase in the platform workflow |
| `supported_images` | `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer` |
| `opt_in_images_not_supported` | `monitor-runtime`, `scanner-worker` |
| `upgrade_source` | 1.0.2 |
| `rollback_policy` | blocked_by_migration |
| `backup_restore_profile` | bounded restore-to-clean-environment drill; no RPO/RTO claim |
| `dr_evidence_level` | bounded_restore_drill |
| `certification_status` | hosted_certified_release_commit |
| `limits` | docs/release/known-limitations.md |
| `release` | tag `v1.0.3`, decision `GO` |

### Profile `ephemeral-ci`

| Field | Value |
|---|---|
| `dataobs_version` | 1.0.2 |
| `kubernetes_version` | 1.30 (single-node Kind with Calico) |
| `helm_version` | 4.3.x (azure/setup-helm@v4, not version-pinned; v4.3.3 observed) |
| `elasticsearch_version` | 9.5.7 |
| `keycloak_version` | 26.0.7 |
| `oidc_profile` | Authorization Code + PKCE S256; Keycloak test realm only |
| `installation_topology` | Kind; external TLS/authenticated Elasticsearch and Keycloak |
| `ha_profile` | non-ha |
| `capacity_profile` | small |
| `tenant_isolation_profile` | adversarial multi-tenant phase in the platform workflow |
| `supported_images` | `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer` |
| `opt_in_images_not_supported` | `monitor-runtime`, `scanner-worker` |
| `upgrade_source` | 1.0.1 |
| `rollback_policy` | application_only_no_migration_change |
| `backup_restore_profile` | bounded restore-to-clean-environment drill; no RPO/RTO claim |
| `dr_evidence_level` | bounded_restore_drill |
| `certification_status` | hosted_certified_release_commit |
| `limits` | docs/release/known-limitations.md |
| `release` | tag `v1.0.2`, decision `GO` |

### Profile `ephemeral-ci`

| Field | Value |
|---|---|
| `dataobs_version` | 1.0.1 |
| `kubernetes_version` | 1.30 (single-node Kind with Calico) |
| `helm_version` | 4.3.x (azure/setup-helm@v4, not version-pinned; v4.3.3 observed) |
| `elasticsearch_version` | 9.5.7 |
| `keycloak_version` | 26.0.7 |
| `oidc_profile` | Authorization Code + PKCE S256; Keycloak test realm only |
| `installation_topology` | Kind; external TLS/authenticated Elasticsearch and Keycloak |
| `ha_profile` | non-ha |
| `capacity_profile` | small |
| `tenant_isolation_profile` | adversarial multi-tenant phase in the platform workflow |
| `supported_images` | `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer` |
| `opt_in_images_not_supported` | `monitor-runtime`, `scanner-worker` |
| `upgrade_source` | 1.0.0 |
| `rollback_policy` | application_only_no_migration_change |
| `backup_restore_profile` | bounded restore-to-clean-environment drill; no RPO/RTO claim |
| `dr_evidence_level` | bounded_restore_drill |
| `certification_status` | hosted_certified_release_commit |
| `limits` | docs/release/known-limitations.md |
| `release` | tag `v1.0.1`, decision `GO` |

### Profile `ephemeral-ci`

| Field | Value |
|---|---|
| `dataobs_version` | 1.0.0 |
| `kubernetes_version` | 1.30 (single-node Kind with Calico) |
| `helm_version` | 4.3.x (azure/setup-helm@v4, not version-pinned; v4.3.3 observed) |
| `elasticsearch_version` | 9.5.7 |
| `keycloak_version` | 26.0.7 |
| `oidc_profile` | Authorization Code + PKCE S256; Keycloak test realm only |
| `installation_topology` | Kind; external TLS/authenticated Elasticsearch and Keycloak |
| `ha_profile` | non-ha |
| `capacity_profile` | small |
| `tenant_isolation_profile` | adversarial multi-tenant phase in the platform workflow |
| `supported_images` | `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer` |
| `opt_in_images_not_supported` | `monitor-runtime`, `scanner-worker` |
| `upgrade_source` | none |
| `rollback_policy` | rollback_not_applicable_first_release |
| `backup_restore_profile` | bounded restore-to-clean-environment drill; no RPO/RTO claim |
| `dr_evidence_level` | bounded_restore_drill |
| `certification_status` | hosted_certified_release_commit |
| `limits` | docs/release/known-limitations.md |
| `release` | tag `v1.0.0`, decision `GO` |
