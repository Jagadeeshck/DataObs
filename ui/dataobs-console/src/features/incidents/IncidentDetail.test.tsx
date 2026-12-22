// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";
vi.mock("../../state/context", () => ({
  useProductContext: () => ({
    tenant: "t1",
    environment: "prod",
    refreshGeneration: 0,
  }),
}));
vi.mock("react-router-dom", () => ({
  useParams: () => ({ incidentId: "inc-1" }),
}));
vi.mock("../lineage/LineageGraph", () => ({
  LineageGraph: () => <div data-testid="graph" />,
}));
const fetchLineage = vi.fn();
vi.mock("../lineage/lineageClient", () => ({
  fetchLineage: (...a: unknown[]) => fetchLineage(...a),
}));
const detail = vi.fn();
const timeline = vi.fn();
const preview = vi.fn();
const mutate = vi.fn();
vi.mock("../../api/incidents", () => ({
  incidentsApi: {
    detail: (...a: unknown[]) => detail(...a),
    timeline: (...a: unknown[]) => timeline(...a),
    preview: (...a: unknown[]) => preview(...a),
    mutate: (...a: unknown[]) => mutate(...a),
  },
}));
import { IncidentDetail } from "./IncidentDetail";
import { parseLineage } from "../lineage/lineageModel";
const item = {
  id: "inc-1",
  title: "Orders freshness breach",
  state: "investigating",
  severity: "high",
  owner: "payments-oncall",
  affected_assets: ["asset-orders"],
  affected_asset_count: 1,
  occurrence_count: 2,
  last_observed_at: "2026-10-28T11:20:00Z",
  data_status: "complete",
  severity_factors: { quality: "breached" },
  impact_summary: "Stale data.",
  finding_references: ["f-0"],
  latest_evidence: [{ kind: "freshness" }],
  revision: "1",
  evidence_coverage: "complete",
  warnings: [],
  missing_inputs: [],
  request_id: "r",
};
const lineage = parseLineage({
  root: { asset_id: "asset-orders" },
  nodes: [
    { id: "asset-orders", asset_id: "asset-orders", depth: 0 },
    { id: "dash", asset_id: "dash", depth: 1 },
  ],
  edges: [
    {
      edge_id: "e1",
      source_asset_id: "asset-orders",
      target_asset_id: "dash",
      relationship_type: "direct",
      confidence: 0.9,
      job_id: "orders.daily",
      run_id: "run-7",
      observed_at: "2026-10-28T10:00:00Z",
    },
  ],
  data_status: "available",
});
const setup = (
  opts: { lineage?: "ok" | "404" | "fail"; assets?: string[] } = {},
) => {
  detail.mockResolvedValue({
    ...item,
    affected_assets: opts.assets ?? item.affected_assets,
  });
  timeline.mockResolvedValue({
    items: [
      {
        event_id: "2",
        event_type: "state",
        timestamp: "2026-10-28T10:40:00Z",
        actor: "alice",
        summary: "Moved to investigating",
      },
      {
        event_id: "1",
        event_type: "finding",
        timestamp: "2026-10-28T10:20:00Z",
        actor: "dataobs",
        summary: "Freshness finding linked",
      },
    ],
  });
  if (opts.lineage === "404")
    fetchLineage.mockRejectedValue(new ApiError("nf", 404));
  else if (opts.lineage === "fail")
    fetchLineage.mockRejectedValue(new ApiError("x", 500));
  else fetchLineage.mockResolvedValue(lineage);
  return render(<IncidentDetail />);
};
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
describe("IncidentDetail investigation layout", () => {
  it("renders timeline oldest first, impact via tenant-scoped lineage, and related changes", async () => {
    setup();
    expect(
      await screen.findByRole("heading", { name: "Orders freshness breach" }),
    ).toBeTruthy();
    const steps = screen.getAllByText(
      /Freshness finding linked|Moved to investigating/,
    );
    expect(steps[0].textContent).toBe("Freshness finding linked");
    await waitFor(() => expect(screen.getByTestId("graph")).toBeTruthy());
    expect(fetchLineage.mock.calls[0][0]).toMatchObject({
      tenant: "t1",
      environment: "prod",
      root: "asset-orders",
    });
    expect(screen.getByRole("button", { name: "dash" })).toBeTruthy();
    expect(screen.getByText(/Job orders.daily/)).toBeTruthy();
    expect(screen.getByText(/90% confidence/)).toBeTruthy();
  });
  it("shows missing when lineage returns 404 and unavailable on other failures, never zero", async () => {
    setup({ lineage: "404" });
    expect(
      await screen.findByText(/No lineage has been observed/),
    ).toBeTruthy();
    cleanup();
    setup({ lineage: "fail" });
    expect(await screen.findByText(/not a measured zero/)).toBeTruthy();
  });
  it("skips lineage and says so when no asset is linked", async () => {
    setup({ assets: [] });
    expect(
      await screen.findByText(/lineage impact was not evaluated/),
    ).toBeTruthy();
    expect(fetchLineage).not.toHaveBeenCalled();
    expect(
      (
        screen.getByRole("button", {
          name: "Preview rerun scan",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
  it("only previews actions; execution stays disabled and no mutation is sent", async () => {
    preview.mockResolvedValue({
      target: { type: "asset", id: "asset-orders", revision: "1" },
      preview_generation: 1,
      expires_at: "x",
      risk: "low",
      provider_state: "not_configured",
      policy_decision: "allow",
      approval_required: true,
      timeout_seconds: 30,
      verification_plan: "v",
      rollback_description: "r",
      warnings: ["w"],
    });
    setup();
    fireEvent.click(
      await screen.findByRole("button", { name: "Preview rerun scan" }),
    );
    const exec = await screen.findByRole("button", {
      name: "Execute unavailable",
    });
    expect((exec as HTMLButtonElement).disabled).toBe(true);
    expect(mutate).not.toHaveBeenCalled();
  });
});
