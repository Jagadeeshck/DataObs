---
claims_reviewed: moved
---
> Moved from the former `docs/wiki/operations-wiki.md`. The text below is kept as written.

!!! warning "Status of the tools named on this page"
    This page lists routine tasks, not capabilities. No capability-ledger entry exists for ServiceNow, so a ServiceNow incident push is not a supported or evidenced integration. Elasticsearch ML anomaly review is not a validated capability either: the quality monitor ML detector is part of `monitoring.runtime`, and the ledger lists that capability as `functional_unvalidated` with release readiness `blocked`. The `monitor-runtime` worker is opt-in and not part of the v1.0.0 supported platform ([known limitations](known-limitations.md)). Check [Capability status](../status/status-by-area.md) before relying on any step.

# DataObs Operations Wiki

## What operators do daily
- Check failed quality/freshness jobs.
- Review top anomalies from Elasticsearch ML.
- Triage critical incidents pushed to ServiceNow.
- Validate that OTEL ingest latency remains within SLA.

## Standard runbooks
1. **Freshness breach**
   - Verify source job status.
   - Check late-arriving partition data.
   - Correlate with upstream pipeline retries.

2. **Schema drift**
   - Identify breaking column changes.
   - Run impact analysis in lineage graph.
   - Trigger producer contract workflow.

3. **High anomaly score (ML)**
   - Inspect anomaly timeline and influencer fields.
   - Confirm whether traffic/seasonality explains spike.
   - Create/update suppression rule if false positive.

## Weekly governance review
- Data contract compliance by domain.
- Incident MTTR and recurrence trends.
- Model precision/recall review for ML alerts.
- Cost review for index retention and collector throughput.
