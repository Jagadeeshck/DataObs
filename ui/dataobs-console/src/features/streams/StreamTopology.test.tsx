// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StreamTopology, parseProducers } from "./StreamTopology";

const fresh = "2026-11-01T11:59:00Z";
const envelope = (data: unknown) => ({
  data,
  data_status: "complete",
  warnings: [],
  missing_inputs: [],
  observed_at: fresh,
  source_coverage: [],
});
vi.mock("../../api/client", () => ({
  api: {
    streamSection: vi.fn(
      async (_t: string, _e: string, _r: string, _id: string, name: string) =>
        name === "consumer-groups"
          ? envelope([
              { group_id: "billing", total_lag: 0, observed_at: fresh },
              { group_id: "search", total_lag: null, observed_at: fresh },
            ])
          : name === "throughput"
            ? envelope({ producer_rate: [{ observed_at: fresh, value: 12 }] })
            : envelope([{ role: "producer", client_id: "checkout" }]),
    ),
  },
}));
// jsdom has no canvas: Cytoscape cannot start, and the accessible table is the view under test.
HTMLCanvasElement.prototype.getContext = () => null;
afterEach(cleanup);

describe("StreamTopology", () => {
  it("renders the accessible table with lag, throughput and distinct states", async () => {
    render(
      <StreamTopology
        tenant="t"
        environment="prod"
        topic="orders"
        now={() => Date.parse("2026-11-01T12:00:00Z")}
      />,
    );
    await waitFor(() => expect(screen.getByText("billing")).toBeTruthy());
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getAllByText("lag 0").length).toBeGreaterThan(0);
    expect(screen.getByText("lag unknown")).toBeTruthy();
    expect(screen.getAllByText("0 Measured zero").length).toBeGreaterThan(0);
    expect(screen.getAllByText("? Unknown").length).toBeGreaterThan(0);
    expect(
      screen.getByLabelText("Evidence state legend").children,
    ).toHaveLength(10);
  });
  it("keeps only explicit producers", () => {
    expect(
      parseProducers([
        { role: "producer", client_id: "a" },
        { role: "consumer", client_id: "b" },
        { client_id: "c" },
      ]),
    ).toEqual([{ id: "a", label: "a" }]);
  });
});
