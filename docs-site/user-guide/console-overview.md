---
ledger: [console.command, console.validation]
---
# Console overview

The DataObs Console is the React web application for browsing evidence. It reads from the DataObs API. It never talks to Elasticsearch directly and never holds Elasticsearch or Kibana credentials.

## Routes

| Route | What it opens |
|---|---|
| `/login` | Sign in. See [First login and tenancy](../getting-started/first-login-and-tenancy.md). |
| `/auth/callback` | OIDC authentication callback. |
| `/logout` | Sign out. |
| `/unauthorised` | Shown when access is denied. |
| `/diagnostics/console` | Console diagnostics. Needs the `console:admin` permission in `routes.ts`. |

## Navigation

The route table in `ui/dataobs-console/src/app/routes.ts` groups pages as Overview, Observe, Respond, Configure and System. The product navigation note describes workspaces named Home, Observe, Investigate, Respond, Integrate and Admin, and says the capability list changes with the workspace. The two names differ. Which one the current build shows: unverified.

- **Quick Find:** press `/` or Ctrl/Cmd+K outside a form. It searches workspace names, capability labels and bounded operational entities.
- **Activity:** stays in the global header.
- **Narrow screens:** a labelled menu button opens the navigation drawer.
- **Sidebar collapse:** stores only a boolean presentation preference (`dataobs:shell:collapsed`).

## What you can see depends on your access

Tenant, environment, permissions and capability states come from `GET /api/v1/auth/me`. Tenant and environment values in a URL are never authoritative. A capability is absent when its backend permission is missing. A capability shown as unavailable or not configured needs inspection of the authenticated capability state. After you switch context, stale entity pages return to a safe capability parent and in-flight requests are cancelled.

## How the Console shows evidence

Pages distinguish a measured zero from `unknown`, `not_configured`, `unavailable`, `stale` and `partial`. A missing value is never displayed as zero. See [Evidence states](../concepts/evidence-states.md).

## Browsers and accessibility

The beta targets current Chromium, Firefox and WebKit-compatible browsers at widths from 320 to 1440 CSS pixels. Shared surfaces have visible focus, skip navigation, route titles and reduced-motion handling. The source states that a workflow definition is not evidence, and that browser support is shown only by an exact-commit artifact.

## Troubleshooting navigation

1. Confirm `/api/v1/auth/me` returns the expected tenants, environments, permissions and capability states.
2. If a capability is missing, check its backend permission first.
3. To clear the persisted sidebar preference, reset only `dataobs:shell:collapsed`.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-console.command.md"

--8<-- "docs-site/generated/capability-console.validation.md"

## Evidence gaps

- The ledger tracks browser and accessibility validation as its own capability. Read its row below before treating the browser-support statement above as validated.
- Which navigation labels the current build displays: unverified.
- Walkthrough of a first session in the real UI: not documented in source: unverified.

## Sources

[`docs/product/console-navigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/product/console-navigation.md), [`docs/operations/console-navigation-troubleshooting.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/console-navigation-troubleshooting.md), [`docs/operations/console-browser-support.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/console-browser-support.md), [`docs/demo/dataobs-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/dataobs-console.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
