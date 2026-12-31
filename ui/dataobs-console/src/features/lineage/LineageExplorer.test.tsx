// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";

vi.mock("../../state/context", () => ({
  useProductContext: () => ({
    tenant: "t1",
    environment: "prod",
    refreshGeneration: 0,
  }),
}));
let initialUrl = "/lineage";
vi.mock("react-router-dom", () => ({
  useSearchParams: () => {
    const [p, set] = useState(
      () => new URLSearchParams(initialUrl.split("?")[1] ?? ""),
    );
    return [p, (n: URLSearchParams) => set(new URLSearchParams(n))] as const;
  },
}));
vi.mock("./LineageGraph", () => ({
  LineageGraph: () => <div data-testid="graph" />,
}));
const fetchLineage = vi.fn();
vi.mock("./lineageClient", () => ({
  fetchLineage: (...a: unknown[]) => fetchLineage(...a),
}));
import { LineageExplorer } from "./LineageExplorer";
import { parseLineage } from "./lineageModel";

const e = (id: string, s: string, t: string) => ({
  edge_id: id,
  source_asset_id: s,
  target_asset_id: t,
  relationship_type: "inferred",
  confidence: 0.6,
  evidence_refs: ["ev-9"],
});
const graph = (extra = {}) =>
  parseLineage({
    root: { asset_id: "b" },
    nodes: [
      { id: "a", asset_id: "a", depth: 1 },
      { id: "b", asset_id: "b", depth: 0 },
      { id: "c", asset_id: "c", depth: 1 },
    ],
    edges: [e("e1", "a", "b"), e("e2", "b", "c")],
    data_status: "available",
    truncated: false,
    ...extra,
  });
const renderAt = (url: string) => {
  initialUrl = url;
  return render(<LineageExplorer />);
};
afterEach(() => {
  cleanup();
  fetchLineage.mockReset();
});

describe("LineageExplorer", () => {
  it("shows the idle state and an empty accessible table with no root", () => {
    renderAt("/lineage");
    expect(
      screen.getByRole("heading", { name: "Lineage Explorer" }),
    ).toBeTruthy();
    expect(screen.getByText(/No lineage selected/)).toBeTruthy();
    expect(screen.getByText("No observed edges")).toBeTruthy();
    expect(fetchLineage).not.toHaveBeenCalled();
  });

  it("disables the include-stale toggle until edge staleness is evaluated", () => {
    renderAt("/lineage");
    const box = screen.getByRole("checkbox", { name: /Include stale edges/ });
    expect((box as HTMLInputElement).disabled).toBe(true);
  });
  it("renders edges, confidence and evidence in the accessible table", async () => {
    fetchLineage.mockResolvedValue(graph());
    renderAt("/lineage?root=b&depth=2");
    await waitFor(() => expect(screen.getByRole("table")).toBeTruthy());
    expect(fetchLineage.mock.calls[0][0]).toMatchObject({
      root: "b",
      depth: 2,
      direction: "both",
    });
    expect(screen.getAllByText("60%").length).toBeGreaterThan(0);
    expect(screen.getAllByText("1 reference(s)")).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: /Inferred/ })[0]);
    expect(screen.getByText("Edge evidence")).toBeTruthy();
    expect(screen.getByText("ev-9")).toBeTruthy();
  });

  it("announces truncation as a partial notice", async () => {
    fetchLineage.mockResolvedValue(
      graph({ truncated: true, data_status: "partial" }),
    );
    renderAt("/lineage?root=b");
    expect(
      await screen.findByText(/does not represent the complete blast radius/),
    ).toBeTruthy();
    expect(screen.getByText("Partial", { selector: "strong" })).toBeTruthy();
  });

  it("separates measured zero from missing", async () => {
    fetchLineage.mockResolvedValue(
      graph({ edges: [], data_status: "available" }),
    );
    renderAt("/lineage?root=b");
    expect(await screen.findByText(/contains 0 edges/)).toBeTruthy();
    cleanup();
    fetchLineage.mockResolvedValue(
      graph({ edges: [], data_status: "missing" }),
    );
    renderAt("/lineage?root=b");
    expect(await screen.findByText(/not a measured zero/)).toBeTruthy();
  });

  it("maps HTTP outcomes to missing, unavailable and error", async () => {
    for (const [status, label] of [
      [404, "Missing"],
      [503, "Unavailable"],
      [500, "Error"],
    ] as const) {
      fetchLineage.mockRejectedValue(new ApiError("x", status, "req-1"));
      renderAt("/lineage?root=b");
      expect(
        await screen.findByText(label, { selector: "strong" }),
      ).toBeTruthy();
      expect(screen.getByText("Request ID: req-1")).toBeTruthy();
      cleanup();
    }
  });

  it("traverses nodes by keyboard and selects them", async () => {
    fetchLineage.mockResolvedValue(graph());
    renderAt("/lineage?root=b");
    const list = await screen.findByRole("list", {
      name: "Lineage nodes by layer",
    });
    const buttons = () => Array.from(list.querySelectorAll("button"));
    expect(buttons().map((b) => b.textContent)).toEqual([
      "aupstream 1",
      "broot",
      "cdownstream 1",
    ]);
    fireEvent.keyDown(buttons()[0], { key: "ArrowDown" });
    expect(buttons()[1].getAttribute("aria-pressed")).toBe("true");
    fireEvent.keyDown(buttons()[1], { key: "ArrowRight" });
    expect(buttons()[2].getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("Re-root here")).toBeTruthy();
  });

  it("offers a column input only in column mode", () => {
    renderAt("/lineage");
    expect(screen.queryByLabelText("Column")).toBeNull();
    fireEvent.change(screen.getByLabelText("Mode"), {
      target: { value: "column" },
    });
    expect(screen.getByLabelText("Column")).toBeTruthy();
  });
});
