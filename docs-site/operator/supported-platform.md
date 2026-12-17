---
ledger: [platform.beta_deployment_package, platform.upgrades]
---
# What "supported" means here
DataObs uses the word "supported" for one thing: the platform profile recorded in `docs/release/supported-platform-matrix.yaml`. It does not apply to individual connectors, identity providers, topologies or Console features. Their evidence status is the ledger state shown on each page.

## Platform profile
--8<-- "docs-site/includes/versions.md"
--8<-- "docs-site/generated/platform-profile.md"

The full prerequisites and a plain-language reading of this table are on [Platform profile and prerequisites](prerequisites-and-profile.md).

## Release evidence by capability
The beta certification manifest lists the capabilities whose workflows were mandatory for the release decision. It does not make every other capability supported, and the optional entry had no qualifying run. This table is generated from `docs/release/beta-1-certification-manifest.yaml`.

--8<-- "docs-site/generated/certified-capabilities.md"

Capability states stay governed separately in the ledger. A capability in this manifest can still be `functional_unvalidated` in the ledger, because the ledger tracks every validation dimension and the manifest tracks a workflow.

## Evidence status
--8<-- "docs-site/generated/capability-platform.beta_deployment_package.md"
--8<-- "docs-site/generated/capability-platform.upgrades.md"

## Connectors
No scanner, database connector or cloud provider connector is claimed as supported. `docs/release/provider-compatibility.yaml` lists no providers and defaults to `unvalidated`. See [Integrations and onboarding](../user-guide/integrations-and-onboarding.md).

## Where the decision is recorded
The release decision is recorded in the GitHub release. See [`docs/release/known-limitations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) and [Release candidate v1.0.0 (history)](release-v1.0.0.md).
