# User guide
This guide covers each area of the DataObs Console. Every page lists the Console routes it covers (taken from `ui/dataobs-console/src/app/routes.ts`), describes behavior only where a repository source states it, shows the capability-ledger evidence for that area, and ends with an **Evidence gaps** section. Where no source describes a behavior, the page says "not documented in source: unverified" instead of describing it.

!!! note "Reading the status tables"
    Each area embeds rows from `docs/product/capability-ledger.yaml`. A state of `functional_unvalidated` or `foundation` means the capability exists in code and has not passed the validation the ledger requires. None of the Console areas has the `validated` state today. Read [Evidence states](../concepts/evidence-states.md) first. The Console shows a measured zero, a missing value, a stale value and an unknown value as different things, and so do these pages.

| Area | Page |
|---|---|
| Console shell, navigation, access | [Console overview](console-overview.md) |
| Home, dashboards, activity | [Command Center](command-center.md) |
| Topic and group inventory, reliability | [Streams](streams.md), [Stream 360](stream-360.md), [Cluster 360](cluster-360.md), [Connector and Schema 360](connector-schema-360.md) |
| Pathway inventory and investigation | [Pathways](pathways.md) |
| Quality evidence, monitors, contracts, SLOs | [Quality, monitors and data contracts](quality-and-monitors.md) |
| Jobs and runs | [Jobs and runs](jobs-and-runs.md) |
| Lineage and assets | [Lineage and assets](lineage.md) |
| Data products and trust | [Data products and asset trust](data-products.md) |
| Incidents and approval-bound response | [Incidents](incidents.md) |
| Sources and onboarding | [Integrations and onboarding](integrations-and-onboarding.md) |
| Find and investigate | [Search, catalog and investigation](search-and-navigation.md) |
| Roles and platform operations | [Administration and access](administration-and-access.md) |
