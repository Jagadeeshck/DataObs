# Evidence states

DataObs separates what is implemented from what is validated. Three vocabularies are used.

## Capability implementation state

From `docs/product/capability-status-definitions.md`:

| State | Meaning |
|---|---|
| `validated` | Executable, and all applicable hosted, real-stack, browser, accessibility, security, scale and upgrade evidence has passed. |
| `functional_unvalidated` | The principal workflow is executable, but required validation evidence is missing. |
| `foundation` | Meaningful domain, storage, service or API implementation exists, but the user or operator workflow is incomplete. |
| `scaffold` | Placeholder, static example, interface, route shell or non-executable contract only. |
| `not_started` | No meaningful implementation in the current product tree. |
| `deprecated` | Retained temporarily, outside the target architecture. |
| `optional_integration` | Interoperability or export path that is not an authoritative DataObs product plane. |

Release readiness is independent: `blocked`, `internal_alpha`, `design_partner`, `production_candidate`. A `validated` capability does not make the whole product ready for production.

## "Certified" and "supported" <!-- claim: definition -->

`certified` is not a ledger state. <!-- claim: definition --> In this site, certification refers to the hosted release evidence recorded for v1.0.0 in `docs/release/supported-platform-matrix.yaml` (profile `ephemeral-ci`) and the capabilities listed in `docs/release/beta-1-certification-manifest.yaml`. "Supported" applies only to that profile. A capability is not supported because it is implemented or locally tested.

## Validation dimensions

Each capability has ten independent dimensions: `unit`, `integration`, `real_stack`, `hosted_ci`, `browser`, `accessibility`, `security`, `scale`, `upgrade`, `release`. Each is one of:

| Value | Meaning |
|---|---|
| `passed` | Executed and passed. |
| `failed` | Executed and failed. |
| `defined_not_run` | A test is defined but there is no executed evidence. |
| `not_applicable` | The dimension does not apply. |
| `missing` | No evidence or definition. |

A test definition is not a test execution. Local execution is not hosted evidence.

## Evidence classes

Security evidence has the classes `local`, `hosted` and `hosted_static` (`docs/security/evidence-classes.md`). `hosted_static` evidence can support `hosted_tested` and never a higher rank. An empty scan result is not proof of scanner coverage.

## Data states in the product

Data shown in the product distinguishes **measured zero** from **missing**, **stale**, **unavailable**, **partial**, **unknown** and **error**. A value of zero means something was observed and the count was zero. The other states mean that the observation is absent, old, incomplete or failed. A gate with no retained exact-SHA evidence is pending, not passed.

See the generated [Capability status](../status/status-by-area.md) page for the current counts and per-capability state.
