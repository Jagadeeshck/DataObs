// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { stateTokens } from "../../visualization/tokens";
import { buildScorecard } from "./scorecardModel";

const section = vi.fn();
vi.mock("../../api/client", () => ({
  api: { dataProductSection: (...a: unknown[]) => section(...a) },
}));
import { ProductScorecard } from "./ProductScorecard";

afterEach(() => {
  cleanup();
  section.mockReset();
});

describe("buildScorecard", () => {
  it("never reports healthy trust and never invents SLO burn or consumers", () => {
    const panels = buildScorecard(
      {
        data_status: "available",
        source_coverage: 1,
        missing_evidence: [],
        active_members: [],
      },
      false,
    );
    const by = Object.fromEntries(panels.map((p) => [p.key, p]));
    expect(by.trust.state).not.toBe("healthy");
    expect(by.slo.state).toBe("unavailable");
    expect(by.consumers.state).toBe("unavailable");
    expect(by.trust.headline).toMatch(/No trust score/);
  });
  it("keeps partial evidence partial and flags missing evidence", () => {
    const t = buildScorecard(
      {
        data_status: "partial",
        source_coverage: 0.5,
        missing_evidence: ["lineage"],
      },
      false,
    )[0];
    expect(t.state).toBe("partial");
    expect(t.facts[1].value).toBe("lineage");
  });
  it("distinguishes measured zero from truncated members", () => {
    const zero = buildScorecard({ active_members: [] }, false)[2].facts[0];
    expect(zero.state).toBe("measured-zero");
    const trunc = buildScorecard(
      { active_members: [], truncated: true },
      false,
    )[2].facts[0];
    expect(trunc.state).toBe("partial");
  });
  it("reports error without a trust claim", () => {
    expect(buildScorecard(undefined, true).map((p) => p.state)).toEqual([
      "error",
      "unavailable",
      "error",
    ]);
  });
});

describe("ProductScorecard", () => {
  it("renders state with text and icon, not colour alone", async () => {
    section.mockResolvedValue({
      data_status: "partial",
      source_coverage: 0.5,
      missing_evidence: ["lineage", "pathways"],
      active_members: ["a"],
      direct_upstream_products: [],
    });
    render(<ProductScorecard tenant="t" environment="prod" productId="p" />);
    await waitFor(() => screen.getByText("No trust score computed"));
    expect(
      screen.getAllByText(stateTokens.partial.label).length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("50%")).toBeTruthy();
    expect(screen.getByText("lineage, pathways")).toBeTruthy();
    expect(section).toHaveBeenCalledWith(
      "t",
      "prod",
      "p",
      "impact",
      expect.anything(),
    );
  });
  it("shows an alert on failure", async () => {
    section.mockRejectedValue(new Error("x"));
    render(<ProductScorecard tenant="t" environment="prod" productId="p" />);
    await waitFor(() => screen.getAllByRole("alert"));
  });
  it("renders only the SLO panel when asked", async () => {
    section.mockResolvedValue({});
    render(
      <ProductScorecard
        tenant="t"
        environment="prod"
        productId="p"
        only="slo"
      />,
    );
    await waitFor(() => screen.getByText("No burn rate available"));
    expect(screen.queryByText("Consumers")).toBeNull();
  });
});
