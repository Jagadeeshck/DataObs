import { defineConfig, devices } from "@playwright/test";

// Demo harness only (scripts/demo/run.sh). Visits the live demo Console and writes screenshots plus console-results.json.
export default defineConfig({
  testDir: "./e2e-demo",
  testMatch: /\.demo\.ts$/,
  outputDir: "test-results/demo",
  workers: 1,
  timeout: 120_000,
  use: {
    baseURL: process.env.DEMO_BASE_URL ?? "http://127.0.0.1:3000",
    ...devices["Desktop Chrome"],
  },
  projects: [{ name: "chromium" }],
});
