export const visualizationLimits = {
  timeSeriesPointsPerSeries: 2_000,
  dashboardPointsPerSeries: 500,
  topologyNodes: 100,
  topologyEdges: 200,
} as const;
export const semanticTokens = {
  health: {
    healthy: "var(--viz-health-healthy)",
    warning: "var(--viz-health-warning)",
    critical: "var(--viz-health-critical)",
    unknown: "var(--viz-health-unknown)",
  },
  evidence: {
    measured: "var(--viz-evidence-measured)",
    estimated: "var(--viz-evidence-estimated)",
    inferred: "var(--viz-evidence-inferred)",
    forecast: "var(--viz-evidence-forecast)",
  },
  availability: {
    available: "var(--viz-available)",
    partial: "var(--viz-partial)",
    stale: "var(--viz-stale)",
    missing: "var(--viz-missing)",
    unknown: "var(--viz-unknown)",
    unavailable: "var(--viz-unavailable)",
  },
} as const;
/**
 * One entry per evidence/health state. The CSS custom property is defined for the
 * dark and light themes in src/styles/global.css; the icon and label are the
 * non-colour cues that must accompany the colour. Names are a stable contract.
 */
export const stateTokens = {
  healthy: { token: "--state-healthy", icon: "✓", label: "Healthy" },
  warning: { token: "--state-warning", icon: "▲", label: "Warning" },
  critical: { token: "--state-critical", icon: "✖", label: "Critical" },
  "measured-zero": {
    token: "--state-measured-zero",
    icon: "0",
    label: "Measured zero",
  },
  missing: { token: "--state-missing", icon: "∅", label: "No observation" },
  stale: { token: "--state-stale", icon: "◷", label: "Stale" },
  unavailable: {
    token: "--state-unavailable",
    icon: "⊘",
    label: "Unavailable",
  },
  partial: { token: "--state-partial", icon: "◐", label: "Partial coverage" },
  unknown: { token: "--state-unknown", icon: "?", label: "Unknown" },
  error: { token: "--state-error", icon: "!", label: "Error" },
} as const;
export type StateName = keyof typeof stateTokens;
export const stateColor = (state: StateName) =>
  `var(${stateTokens[state].token})`;
