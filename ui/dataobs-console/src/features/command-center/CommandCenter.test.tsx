// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { commandFixture } from "../../test/fixtures";
import { topImpactedAssets, parseView, readView, writeView } from "./model";

vi.mock("../../state/context", () => ({
  timeRangeBounds: () => undefined,
  useProductContext: () => ({
    tenant: "t1",
    environment: "prod",
    timeRange: "24h",
    refreshGeneration: 0,
    identity: { displayName: "Operator" },
  }),
}));
vi.mock("react-router-dom", () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => (
    <a href={to}>{children}</a>
  ),
  useNavigate: () => vi.fn(),
  useSearchParams: () => {
    const [p, set] = useState(() => new URLSearchParams());
    return [p, (n: URLSearchParams) => set(new URLSearchParams(n))] as const;
  },
}));
vi.mock("../../api", async () => ({
  ApiError: class ApiError extends Error {},
  api: { commandCenter: vi.fn(async () => commandFixture) },
}));
import { CommandCenter } from "./CommandCenter";

const href = (item: { id: string }) => `/incidents/${item.id}`;
describe("command center model", () => {
  it("groups priority items by entity, severity first, without inventing impact", () => {
    const [first, second] = topImpactedAssets(
      [
        { id: "a", problem: "p", entity: "x", severity: "High" },
        {
          id: "b",
          problem: "p",
          entity: "x",
          severity: "Critical",
          impact: "3 consumers",
        },
        { id: "c", problem: "p", entity: "y", severity: "High" },
      ],
      href,
    );
    expect(first).toMatchObject({
      entity: "x",
      count: 2,
      severity: "Critical",
      impact: "3 consumers",
    });
    expect(first.href).toBe("/flow?entity=x");
    expect(second).toMatchObject({
      entity: "y",
      count: 1,
      impact: undefined,
      href: "/incidents/c",
    });
  });
  it("rejects saved views that do not match the payload", () => {
    expect(
      parseView('{"pillar":"nope","severity":"all"}', commandFixture),
    ).toBeUndefined();
    expect(
      parseView('{"pillar":"data","severity":"bogus"}', commandFixture),
    ).toBeUndefined();
    expect(parseView("{broken", commandFixture)).toBeUndefined();
    expect(
      parseView('{"pillar":"data","severity":"high"}', commandFixture),
    ).toEqual({ pillar: "data", severity: "high" });
  });
  it("scopes saved views by tenant and environment", () => {
    const store = new Map<string, string>();
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };
    writeView("t1", "prod", { pillar: "data", severity: "all" }, storage);
    expect(readView("t1", "prod", commandFixture, storage)).toBeDefined();
    expect(readView("t2", "prod", commandFixture, storage)).toBeUndefined();
    expect(readView("t1", "dev", commandFixture, storage)).toBeUndefined();
  });
});
describe("CommandCenter", () => {
  beforeEach(() => localStorage.clear());
  afterEach(cleanup);
  const renderPage = () => render(<CommandCenter />);
  it("shows honest no-trend state, impacted assets and what changed", async () => {
    renderPage();
    expect(await screen.findByText("Top impacted assets")).toBeTruthy();
    expect(screen.getByText("What changed")).toBeTruthy();
    expect(screen.getAllByText("No trend series reported")).toHaveLength(6);
    expect(screen.getAllByText("No trend evidence").length).toBeGreaterThan(0);
    expect(screen.getAllByText("orders.events.v2")).toHaveLength(2);
  });
  it("saves and clears a view", async () => {
    renderPage();
    fireEvent.click(await screen.findByText("Save current filters"));
    expect(screen.getByText(/View saved in this browser/)).toBeTruthy();
    expect(localStorage.length).toBe(1);
    fireEvent.click(screen.getByText("Clear saved view"));
    expect(localStorage.length).toBe(0);
  });
});
