import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// Runs only when PLAYWRIGHT_LIVE=1 (see playwright.certification.config.ts), against the deployed Console and a real
// Keycloak. Credentials come from the environment of the hosted run and are never written to the repository.
const username = process.env.PLAYWRIGHT_LIVE_USER ?? "";
const password = process.env.PLAYWRIGHT_LIVE_PASSWORD ?? "";

async function signIn(page: Page) {
  await page.goto("/login");
  await page
    .getByRole("button", { name: "Sign in with your identity provider" })
    .click();
  await page.waitForURL(/\/protocol\/openid-connect\/auth/);
  expect(page.url()).toContain("code_challenge_method=S256");
  expect(page.url()).toContain("response_type=code");
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(password);
  await page.locator("#kc-login").click();
  const consoleHost = new URL(String(test.info().project.use.baseURL)).host;
  await page.waitForURL(
    (url) =>
      url.host === consoleHost && !url.pathname.startsWith("/auth/callback"),
  );
  await expect(page.locator("main").first()).toBeVisible();
}

test("credentials are provided by the hosted run", () => {
  expect(username.length).toBeGreaterThan(0);
  expect(password.length).toBeGreaterThan(0);
});

test("sign in through Keycloak with PKCE reaches an authenticated console", async ({
  page,
}) => {
  const apiResponses: { url: string; status: number }[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/api/v1/"))
      apiResponses.push({ url: response.url(), status: response.status() });
  });
  await signIn(page);
  expect(page.url()).not.toMatch(/[?#&](code|access_token|id_token)=/);
  await expect
    .poll(() =>
      apiResponses.some(
        (r) => r.url.includes("/api/v1/auth/me") && r.status === 200,
      ),
    )
    .toBe(true);
  const localStorageDump = await page.evaluate(() =>
    JSON.stringify(window.localStorage),
  );
  expect(localStorageDump).not.toMatch(/eyJ[A-Za-z0-9_-]{8,}\./);
  await expect(page.locator("body")).not.toContainText(
    /eyJ[A-Za-z0-9_-]{8,}\./,
  );
});

test("authenticated console has no serious or critical accessibility violations", async ({
  page,
}) => {
  await signIn(page);
  const violations = (
    await new AxeBuilder({ page }).analyze()
  ).violations.filter((violation) =>
    ["serious", "critical"].includes(violation.impact ?? ""),
  );
  expect(
    violations.map((violation) => `${violation.id}: ${violation.nodes.length}`),
  ).toEqual([]);
});

test("the browser session cannot read another tenant through the API", async ({
  page,
}) => {
  await signIn(page);
  const statuses = await page.evaluate(async () => {
    const entry = Object.keys(window.sessionStorage).find((key) =>
      key.startsWith("oidc.user:"),
    );
    const token = entry
      ? (
          JSON.parse(window.sessionStorage.getItem(entry) ?? "{}") as {
            access_token?: string;
          }
        ).access_token
      : undefined;
    const call = async (tenant: string) =>
      (
        await fetch("/api/v1/auth/me", {
          headers: {
            Authorization: `Bearer ${token}`,
            "X-DataObs-Tenant": tenant,
          },
        })
      ).status;
    return {
      own: await call("tenant-a"),
      other: await call("tenant-b"),
      hasToken: Boolean(token),
    };
  });
  expect(statuses.hasToken).toBe(true);
  expect(statuses.own).toBe(200);
  expect(statuses.other).toBe(403);
});
