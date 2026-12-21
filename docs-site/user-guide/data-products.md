---
ledger: [monitoring.products, quality.asset_trust]
---
# Data products and asset trust

A data product groups assets with an owner and service levels. Trust scores combine reliability evidence for an asset.

## Routes

| Route | What it opens |
|---|---|
| `/data-products` | Data Products. |
| `/data-products/:productId` | One data product. |

## Reading trust

Read the score, confidence and coverage together. A high observed score with low confidence means incomplete evidence, not proven reliability. Start with an applied cap and negative factors, then open the linked SLO, monitor, contract, job, dbt, schema, lineage or ownership record. Missing monitoring, contracts, lineage or ownership are coverage gaps to fix. Compare immutable history and component deltas. Schema events are temporal correlations, not causes.

## Trust and SLO scorecard
The Overview tab of a data product shows three panels, built from `GET /api/v1/data-products/{product_id}/impact`. Each panel carries a state chip with an icon and a text label, so state does not depend on colour.

- **Trust:** the API returns evidence coverage and missing evidence, not a trust score. The Console shows "No trust score computed" and never marks trust healthy.
- **SLO burn:** no data-product SLO or error-budget endpoint exists. The panel shows Unavailable, which is neither a measured zero nor healthy. The SLOs tab shows the same panel.
- **Consumers:** the impact endpoint lists active members and upstream products only. Downstream consumers show as Unavailable, not zero. Member and upstream counts show a measured zero only when the response is not truncated.

If the impact request fails, the panels show Error.

## API

Data product endpoints include `/api/v1/data-products` and `/api/v1/data-products/{product_id}/impact`.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-monitoring.products.md"

--8<-- "docs-site/generated/capability-quality.asset_trust.md"

## Evidence gaps

- Read the ledger rows above for the state of data products, SLOs, Product 360, RCA and asset trust.
- The source for the data intelligence runtime states that some Data Contract and adaptive surfaces must not be advertised as ready for production use.
- Product page layout and ownership workflow in the UI: not documented in source: unverified.

## Sources

[`docs/operations/asset-trust-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/asset-trust-investigation.md), [`docs/operations/team2-data-intelligence-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/team2-data-intelligence-runtime.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
