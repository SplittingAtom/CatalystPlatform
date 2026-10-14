import { expect, test, type Page } from "@playwright/test";

/**
 * aec79f83 — Agents section skeleton, through the browser against the live cluster.
 *   ac-1 Agents section reachable from Foundry nav with tokens theme applied
 *   ac-2 Session list and search work with the pod hibernated
 *   ac-3 Opening a session on a hibernated pod shows the waking state then streams
 * Preconditions: the account's agent pod in WORKSPACE is hibernated (stopped) and has
 * at least one recorded session whose text matches SEARCH_TERM.
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const EMAIL = process.env.CATALYST_E2E_EMAIL ?? "";
const PASSWORD = process.env.CATALYST_E2E_PASSWORD ?? "";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SEARCH_TERM = process.env.AGENTS_E2E_SEARCH ?? "animal";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";

async function signIn(page: Page, baseURL: string) {
  test.skip(!EMAIL || !PASSWORD, "CATALYST_E2E_EMAIL / CATALYST_E2E_PASSWORD not set");
  const resp = await page.request.post(`${API}/auth/login`, { data: { email: EMAIL, password: PASSWORD } });
  expect(resp.ok(), `login ${resp.status()}`).toBeTruthy();
  const { access_token } = (await resp.json()) as { access_token: string };
  const host = new URL(baseURL).hostname;
  await page.context().addCookies([{ name: "catalyst_token", value: access_token, domain: host, path: "/", secure: true, sameSite: "Lax" }]);
  await page.addInitScript((ws: string) => {
    window.localStorage.setItem("foundry.agents.workspace", JSON.stringify(ws));
    window.localStorage.setItem("catalyst-theme", "dark");
  }, WORKSPACE);
}

test("ac-1: Agents is in the Foundry nav and the page renders with the tokens theme", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await page.goto("/");
  const nav = page.getByRole("link", { name: "Agents" });
  await expect(nav).toBeVisible();
  await nav.click();
  await expect(page).toHaveURL(/\/agents$/);
  await expect(page.getByRole("link", { name: "Agents" })).toHaveAttribute("aria-current", "page");
  // tokens theme: the html carries the persisted theme class and the shared CSS variables resolve
  const theme = await page.evaluate(() => ({
    cls: document.documentElement.className,
    primary: getComputedStyle(document.documentElement).getPropertyValue("--primary").trim(),
    glow: getComputedStyle(document.documentElement).getPropertyValue("--glow-color").trim(),
  }));
  expect(theme.cls).toContain("dark");
  expect(theme.primary).not.toBe("");
  expect(theme.glow).not.toBe("");
  await expect(page.getByTestId("agent-presence")).toContainText(/hibernated|awake|waking/, { timeout: 60_000 });
  await page.screenshot({ path: `${SHOTS}/ac1-agents-section.png`, fullPage: true });
});

test("ac-2: sessions list and search come from the record while the pod stays hibernated", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await page.goto("/agents");
  const presence = page.getByTestId("agent-presence");
  await expect(presence).toContainText("hibernated", { timeout: 60_000 });
  const list = page.getByTestId("session-list");
  await expect(list).toBeVisible({ timeout: 30_000 });
  const total = await list.locator("li").count();
  expect(total).toBeGreaterThan(0);
  await page.getByLabel("Search sessions").fill(SEARCH_TERM);
  await expect.poll(async () => list.locator("li").count(), { timeout: 30_000 }).toBeGreaterThan(0);
  const hits = await list.locator("li").count();
  expect(hits).toBeLessThanOrEqual(total);
  await page.getByLabel("Search sessions").fill("zzz-no-such-session-zzz");
  await expect(page.getByText("No sessions match.")).toBeVisible({ timeout: 30_000 });
  await page.getByLabel("Search sessions").fill("");
  await expect(list).toBeVisible({ timeout: 30_000 });
  // browsing never woke the pod
  await expect(presence).toContainText("hibernated");
  await page.screenshot({ path: `${SHOTS}/ac2-sessions-hibernated.png`, fullPage: true });
});

test("ac-3: opening a session on a hibernated pod shows the waking state, then the reply streams", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText("hibernated", { timeout: 60_000 });
  await page.getByRole("button", { name: "New" }).click();
  await expect(page).toHaveURL(/session=/);
  await expect(page.getByTestId("hibernated")).toBeVisible();
  await page.getByLabel("Message").fill("Reply with exactly: skeleton online");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByTestId("waking")).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${SHOTS}/ac3-waking.png`, fullPage: true });
  await expect(page.locator('[data-role="assistant"]')).toContainText("skeleton online", { timeout: 200_000 });
  await expect(page.getByTestId("usage-footer")).toContainText("last turn completed");
  await expect(page.getByTestId("agent-presence")).toContainText("awake", { timeout: 30_000 });
  // the session now carries a title derived from the first message
  await expect(page.getByTestId("session-list")).toContainText("Reply with exactly: skeleton online");
  await page.screenshot({ path: `${SHOTS}/ac3-streamed.png`, fullPage: true });
});
