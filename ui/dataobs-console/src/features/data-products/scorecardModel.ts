import { stateTokens, type StateName } from "../../visualization/tokens";

/** Subset of GET /api/v1/data-products/{id}/impact that the scorecard reads. */
export interface ImpactResponse {
  outputs?: string[];
  active_members?: string[];
  direct_upstream_products?: string[];
  truncated?: boolean;
  missing_evidence?: string[];
  source_coverage?: number | null;
  data_status?: string;
  observed_at?: string;
}

export interface ScorecardPanel {
  key: "trust" | "slo" | "consumers";
  title: string;
  state: StateName;
  headline: string;
  detail: string;
  facts: Array<{ label: string; value: string; state?: StateName }>;
}

const known: Record<string, StateName> = {
  partial: "partial",
  stale: "stale",
  unavailable: "unavailable",
  missing: "missing",
  unknown: "unknown",
  error: "error",
};

/** Maps the API's data_status to a state. "available"/"complete" is the only path to a measured claim. */
export function statusToState(status: string | undefined): StateName {
  if (!status) return "unknown";
  return known[status] ?? (status === "available" ? "healthy" : "unknown");
}

const pct = (v: number) => `${Math.round(v * 100)}%`;

export function buildScorecard(
  impact: ImpactResponse | undefined,
  failed: boolean,
): ScorecardPanel[] {
  const sloPanel: ScorecardPanel = {
    key: "slo",
    title: "SLO burn",
    // No product-scoped SLO endpoint exists in openapi.json (only stream, pathway and job SLOs).
    state: "unavailable",
    headline: "No burn rate available",
    detail:
      "The API has no data-product SLO or error-budget endpoint. This is not a measured zero and not healthy.",
    facts: [],
  };
  if (failed || !impact) {
    return [
      {
        key: "trust",
        title: "Trust",
        state: "error",
        headline: "Trust evidence could not be loaded",
        detail: "The impact request failed. No trust claim is made.",
        facts: [],
      },
      sloPanel,
      {
        key: "consumers",
        title: "Consumers",
        state: "error",
        headline: "Consumers could not be loaded",
        detail: "The impact request failed. Consumers are unknown.",
        facts: [],
      },
    ];
  }
  const missing = impact.missing_evidence ?? [];
  const status = statusToState(impact.data_status);
  const coverage =
    typeof impact.source_coverage === "number" ? impact.source_coverage : null;
  // Trust is never reported as healthy: the API exposes no score, only evidence coverage.
  const trustState: StateName =
    status === "healthy" && missing.length === 0 && coverage === 1
      ? "unknown"
      : status === "healthy"
        ? "partial"
        : status;
  const members = impact.active_members ?? [];
  const upstream = impact.direct_upstream_products ?? [];
  const truncated = Boolean(impact.truncated);
  return [
    {
      key: "trust",
      title: "Trust",
      state: trustState,
      headline: "No trust score computed",
      detail:
        "The API returns evidence coverage, not a score. Read coverage and missing evidence before relying on this product.",
      facts: [
        {
          label: "Reported source coverage",
          value: coverage === null ? "Unknown" : pct(coverage),
          state: coverage === null ? "unknown" : "partial",
        },
        {
          label: "Missing evidence",
          value: missing.length ? missing.join(", ") : "None reported",
          state: missing.length ? "missing" : undefined,
        },
        {
          label: "Observed",
          value: impact.observed_at ?? "Unknown",
          state: impact.observed_at ? undefined : "unknown",
        },
      ],
    },
    sloPanel,
    {
      key: "consumers",
      title: "Consumers",
      state: "unavailable",
      headline: "Downstream consumers not reported",
      detail:
        "The impact endpoint lists members and upstream products only. Downstream consumers are unknown, not zero.",
      facts: [
        {
          label: "Active members",
          value: `${members.length}${truncated ? "+" : ""}`,
          state:
            members.length === 0 && !truncated
              ? "measured-zero"
              : truncated
                ? "partial"
                : undefined,
        },
        {
          label: "Upstream products",
          value: `${upstream.length}${truncated ? "+" : ""}`,
          state:
            upstream.length === 0 && !truncated
              ? "measured-zero"
              : truncated
                ? "partial"
                : undefined,
        },
      ],
    },
  ];
}

export const stateLabel = (s: StateName) => stateTokens[s].label;
