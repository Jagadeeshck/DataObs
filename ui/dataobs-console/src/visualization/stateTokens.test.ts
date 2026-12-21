/** @vitest-environment jsdom */
import { describe, expect, it, beforeEach } from "vitest";
import { stateTokens, type StateName } from "./tokens";
import {
  applyPreferences,
  preferenceKey,
  resolveTheme,
  writeStoredPreferences,
} from "../theme/preferences";

// vitest strips CSS imports, and the package has no Node typings, so read the stylesheet via a dynamic import.
const nodeFs = "node:fs";
const fs = (await import(/* @vite-ignore */ nodeFs)) as {
  readFileSync(path: string, encoding: string): string;
};
const css = fs.readFileSync("src/styles/global.css", "utf8");
const block = (selector: string) => {
  const start = css.indexOf(`${selector} {`);
  expect(start, `missing ${selector}`).toBeGreaterThan(-1);
  return css.slice(start, css.indexOf("\n}", start));
};
const themes = {
  dark: block(':root[data-theme="dark"]'),
  light: block(':root[data-theme="light"]'),
} as const;
const tokenValue = (theme: keyof typeof themes, name: string) => {
  const match = themes[theme].match(
    new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`),
  );
  expect(match, `${name} missing in ${theme}`).not.toBeNull();
  return match![1].toLowerCase();
};
const rgb = (hex: string) =>
  [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const luminance = (hex: string) => {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const mix = (fg: string, bg: string, pct: number) =>
  "#" +
  rgb(fg)
    .map((v, i) => Math.round((v * pct) / 100 + rgb(bg)[i] * (1 - pct / 100)))
    .map((v) => v.toString(16).padStart(2, "0"))
    .join("");
const states = Object.keys(stateTokens) as StateName[];

describe("state tokens", () => {
  it("covers the ten required states", () => {
    expect(states.sort()).toEqual(
      [
        "critical",
        "error",
        "healthy",
        "measured-zero",
        "missing",
        "partial",
        "stale",
        "unavailable",
        "unknown",
        "warning",
      ].sort(),
    );
  });
  it("gives every state a distinct icon and label", () => {
    expect(new Set(states.map((s) => stateTokens[s].icon)).size).toBe(
      states.length,
    );
    expect(new Set(states.map((s) => stateTokens[s].label)).size).toBe(
      states.length,
    );
  });
  for (const theme of ["dark", "light"] as const) {
    describe(`${theme} theme`, () => {
      it("defines a distinct colour token for every state", () => {
        const values = states.map((s) =>
          tokenValue(theme, stateTokens[s].token),
        );
        expect(new Set(values).size).toBe(states.length);
      });
      it("meets 4.5:1 for state colour on surfaces and on its fill", () => {
        for (const s of states) {
          const colour = tokenValue(theme, stateTokens[s].token);
          for (const surface of ["surface-0", "surface-1", "surface-2"])
            expect(
              contrast(colour, tokenValue(theme, `--color-${surface}`)),
              `${s} on ${surface}`,
            ).toBeGreaterThanOrEqual(4.5);
          const fill = mix(colour, tokenValue(theme, "--color-surface-1"), 18);
          expect(contrast(colour, fill), `${s} on fill`).toBeGreaterThanOrEqual(
            4.5,
          );
          expect(
            contrast(tokenValue(theme, "--color-on-state"), colour),
            `${s} on-state`,
          ).toBeGreaterThanOrEqual(4.5);
        }
      });
      it("meets 4.5:1 for text, link and accent tokens on surfaces", () => {
        for (const t of [
          "text-primary",
          "text-secondary",
          "text-muted",
          "text-subtle",
          "link",
          "accent-text",
        ])
          for (const surface of ["surface-0", "surface-1", "surface-2"])
            expect(
              contrast(
                tokenValue(theme, `--color-${t}`),
                tokenValue(theme, `--color-${surface}`),
              ),
              `${t} on ${surface}`,
            ).toBeGreaterThanOrEqual(4.5);
      });
    });
  }
  it("keeps the dark palette identical to the pre-token console", () => {
    expect(tokenValue("dark", "--color-surface-0")).toBe("#07101e");
    expect(tokenValue("dark", "--color-text-primary")).toBe("#dce7f4");
    expect(tokenValue("dark", "--state-healthy")).toBe("#35d49a");
    expect(tokenValue("dark", "--state-critical")).toBe("#fa5b68");
  });
});

describe("theme preference", () => {
  beforeEach(() => localStorage.clear());
  it("defaults to dark without an OS preference and follows prefers-color-scheme: light", () => {
    window.matchMedia = ((q: string) => ({
      matches: false,
      media: q,
    })) as typeof window.matchMedia;
    expect(resolveTheme()).toBe("dark");
    window.matchMedia = ((q: string) => ({
      matches: q.includes("light"),
      media: q,
    })) as typeof window.matchMedia;
    expect(resolveTheme()).toBe("light");
  });
  it("persists in the shared preferences key without dropping other fields", () => {
    localStorage.setItem(
      preferenceKey,
      JSON.stringify({ density: "compact", timezone: "utc" }),
    );
    writeStoredPreferences({ theme: "light" });
    applyPreferences();
    expect(JSON.parse(localStorage.getItem(preferenceKey)!)).toMatchObject({
      density: "compact",
      timezone: "utc",
      theme: "light",
    });
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.dataset.density).toBe("compact");
  });
});
