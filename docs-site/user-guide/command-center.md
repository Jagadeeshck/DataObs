---
ledger: [console.command]
---
# Command Center

The Command Center is the home page of the Console. It links to the other areas and to operational dashboards.

## Routes

| Route | What it opens |
|---|---|
| `/` | Command Center. |
| `/dashboards` | Operational Dashboards. |
| `/dashboards/:dashboardId` | One dashboard. |
| `/activity` | Activity. |
| `/flow` | Data Flow. |

## Operational dashboards

Open **Operational Dashboards** from the Command Center or at `/dashboards`. Choose one of six built-in dashboards or clone one into a private browser view. The header's trusted tenant, environment and time range stay authoritative, with manual refresh and auto-refresh that pauses when the page is hidden.

- Edit mode adds or removes widgets. Labelled, keyboard-friendly buttons move and resize them. Reset restores the template.
- **Open details** goes to the capability's canonical route. **Investigate** opens the Investigation workspace.
- The watchlist is session-scoped, limited to 25 entries and cleared when the trusted tenant or environment changes.

## Activity Center

The Activity Center has three views: All Activity (recent events), Needs Attention (explicit policy matches) and Watchlist (exact entity references).

- **Mark as seen** and **Mark visible as seen** change session-only browser state. They do not acknowledge or resolve anything.
- "No activity observed" means every invoked source succeeded. "Activity is partial" means at least one source failed or timed out. Access-limited messages do not reveal restricted resources.
- Auto-refresh never runs more often than every 30 seconds and respects page visibility.

## Data Flow

`/flow` is named Data Flow in `routes.ts`. What the page shows beyond that: not documented in source: unverified.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-console.command.md"

## Evidence gaps

- The ledger blocker for the Command Center names missing final-head browser and accessibility evidence. Read the table for the current state.
- Contents of each built-in dashboard: not documented in source: unverified.
- Data Flow page behavior: unverified.

## Sources

[`docs/operations/operational-dashboards.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/operational-dashboards.md), [`docs/operations/activity-center.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/activity-center.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
