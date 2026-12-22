import type { CommandCenter, PriorityItem } from "../../api/types";

export const SEVERITY_FILTERS = ["critical", "high", "warning"] as const;
const severityRank = (severity: string) =>
  ({ critical: 3, high: 2, warning: 1 })[severity.toLowerCase()] ?? 0;

export interface ImpactedAsset {
  entity: string;
  count: number;
  severity: string;
  impact?: string;
  owner?: string;
  href: string;
}

/**
 * Groups the server's priority items by entity. Nothing is inferred: severity,
 * impact and owner are copied from the highest-severity item for the entity.
 */
export function topImpactedAssets(
  items: readonly PriorityItem[],
  hrefFor: (item: PriorityItem) => string,
  limit = 5,
): ImpactedAsset[] {
  const byEntity = new Map<string, PriorityItem[]>();
  for (const item of items)
    byEntity.set(item.entity, [...(byEntity.get(item.entity) ?? []), item]);
  return [...byEntity.entries()]
    .map(([entity, group]) => {
      const lead = [...group].sort(
        (a, b) => severityRank(b.severity) - severityRank(a.severity),
      )[0];
      return { entity, group, lead, rank: severityRank(lead.severity) };
    })
    .sort(
      (a, b) =>
        b.rank - a.rank ||
        b.group.length - a.group.length ||
        a.entity.localeCompare(b.entity),
    )
    .slice(0, limit)
    .map(({ entity, group, lead }) => ({
      entity,
      count: group.length,
      severity: lead.severity,
      impact: lead.impact,
      owner: lead.owner,
      // Link to the item itself only when exactly one item explains the row.
      href:
        group.length === 1
          ? hrefFor(lead)
          : `/flow?entity=${encodeURIComponent(entity)}`,
    }));
}
export interface CommandCenterView {
  pillar: string;
  severity: string;
}
const KEY = "dataobs.command-center.view.v1";
const scoped = (tenant: string, environment: string) =>
  `${KEY}:${encodeURIComponent(tenant)}:${encodeURIComponent(environment)}`;

/** Returns only values that are valid for the current payload; anything else is dropped. */
export function parseView(
  raw: string | null,
  data: Pick<CommandCenter, "pillars">,
): CommandCenterView | undefined {
  if (!raw) return undefined;
  try {
    const value = JSON.parse(raw) as Partial<CommandCenterView>;
    const pillar =
      typeof value.pillar === "string" &&
      (value.pillar === "all" ||
        data.pillars.some((p) => p.id === value.pillar))
        ? value.pillar
        : undefined;
    const severity =
      typeof value.severity === "string" &&
      (value.severity === "all" ||
        (SEVERITY_FILTERS as readonly string[]).includes(value.severity))
        ? value.severity
        : undefined;
    return pillar && severity ? { pillar, severity } : undefined;
  } catch {
    return undefined;
  }
}
export function readView(
  tenant: string,
  environment: string,
  data: Pick<CommandCenter, "pillars">,
  storage: Pick<Storage, "getItem"> = localStorage,
) {
  try {
    return parseView(storage.getItem(scoped(tenant, environment)), data);
  } catch {
    return undefined;
  }
}
export function writeView(
  tenant: string,
  environment: string,
  view: CommandCenterView | undefined,
  storage: Pick<Storage, "setItem" | "removeItem"> = localStorage,
) {
  try {
    if (view)
      storage.setItem(scoped(tenant, environment), JSON.stringify(view));
    else storage.removeItem(scoped(tenant, environment));
    return true;
  } catch {
    return false;
  }
}
