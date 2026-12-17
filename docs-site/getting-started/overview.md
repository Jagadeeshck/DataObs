# Overview

DataObs is an Elasticsearch-native Data Observability and Data Streams Monitoring platform. Elasticsearch and Kibana are the authoritative storage and analysis components. OpenTelemetry and OpenLineage are the primary ingestion standards. The DataObs Console is the operational user interface.

## Platform at a glance

Target stack: Elasticsearch / Kibana `9.5.7`, Python client `elasticsearch[async]==9.5.0`, DataObs API and Console `1.0.1`. OpenTelemetry and OpenLineage are the primary ingestion standards.

## What a tenant should be able to learn

The product aims to let a tenant understand what failed, where, when, which assets and consumers were affected, how confident the evidence is, and what safe action is possible. Missing, stale and unknown data is shown separately from a measured zero. The aim is a goal, not a claim: how far each area gets is stated per capability on the [Capability status](../status/status-by-area.md) page.

## What is in the box

| Component | Role |
|---|---|
| API | REST API, tenant and environment enforcement, OIDC authentication |
| Console | React web UI served by nginx, talks to the API |
| Workers | `quality-worker`, `pathway-worker`, `kafka-observer` (supported images in the `ephemeral-ci` profile) |
| Migrations | Forward-only Elasticsearch migrations applied by a Helm hook job |

`monitor-runtime` and `scanner-worker` are opt-in, disabled by default and outside the supported image set. See [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md).

## Where to go next

- Try it locally: [Local demo](quickstart-local.md).
- Sign in and understand tenancy: [First login and tenancy](first-login-and-tenancy.md).
- Deploy it: [Operator guide](../operator/prerequisites-and-profile.md).
- Understand the status words: [Evidence states](../concepts/evidence-states.md).
