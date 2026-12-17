---
ledger: [console.command]
---
# Search, catalog and investigation

Global Search, Catalog Browse and the Investigation workspace help you find an entity and gather related evidence.

## Routes

| Route | What it opens |
|---|---|
| `/search` | Global Search. |
| `/catalog` | Catalog Browse. |
| `/investigate` | Investigation. |
| `/flow` | Data Flow. |
| `/activity` | Activity. |

## Global Search

The `/search` page and Quick Find show provider status without exposing endpoints or backend bodies. To retry, change or resubmit the query. Version 1 supports assets, data products and monitors. Search results do not cover streams, incidents or other entity types.

## Investigation workspace

Start from Global Search or the route-aware **Investigate** action in the shell. Review each provider outcome before reading an empty timeline. Changing the global time range or refreshing cancels and reloads the bounded providers. Open the authoritative detail page for the meaning of an item. Incident and remediation changes cannot be made in the workspace. The relationship graph is an accessible table showing depth one. Stream and lineage intelligence are not included yet.

## Catalog Browse and Data Flow

`routes.ts` names these pages Catalog Browse and Data Flow. Their behavior is not documented in source: unverified.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-console.command.md"

## Evidence gaps

- The investigation workspace and search have no dedicated ledger row. The row above is the Command Center, which lists the Console routes. Treat their validation state as unknown.
- Search over streams and incidents is not available in version 1 of the search feature.

## Sources

[`docs/operations/global-search.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/global-search.md), [`docs/operations/investigation-workspace.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/investigation-workspace.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
