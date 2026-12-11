import { defineConfig, devices } from "@playwright/test";

// PLAYWRIGHT_LIVE=1 selects the live OIDC journey (real Console + Keycloak, Chromium only, no retries so a flaky pass
// cannot hide). Otherwise the mocked certification specs run exactly as before. The live spec lives in ./e2e-live,
// outside the default ./e2e tree, so neither playwright.config.ts nor this config in mocked mode ever collects it and
// no test is ever skipped.
const live = process.env.PLAYWRIGHT_LIVE === "1";
const keycloakSpki = process.env.PLAYWRIGHT_KEYCLOAK_SPKI_SHA256 ?? "";

export default defineConfig({
  testDir: live ? "./e2e-live" : "./e2e/certification",
  timeout: live ? 60_000 : 30_000,
  globalTimeout: 10 * 60_000,
  expect: { timeout: 5_000 },
  retries: live ? 0 : process.env.CI ? 1 : 0,
  // Certification evidence: the CI "browser" artifact uploads playwright-report/ and test-results/.
  reporter: [
    ["list"],
    ["html", { outputFolder: "playwright-report", open: "never" }],
    ["junit", { outputFile: "test-results/junit.xml" }],
  ],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:18080",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
  },
  projects: live
    ? [
        {
          name: "chromium",
          use: {
            ...devices["Desktop Chrome"],
            // Trust only the run's Keycloak certificate (SPKI pin); certificate errors stay fatal for everything else.
            launchOptions: {
              args: [`--ignore-certificate-errors-spki-list=${keycloakSpki}`],
            },
          },
        },
      ]
    : [
        { name: "chromium", use: { ...devices["Desktop Chrome"] } },
        { name: "firefox", use: { ...devices["Desktop Firefox"] } },
        { name: "webkit", use: { ...devices["Desktop Safari"] } },
      ],
});
