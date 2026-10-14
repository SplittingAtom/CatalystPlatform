import { expect, test, type Page } from "@playwright/test";

/**
 * 6a7a0021 — artifact panel, through the browser against the live cluster.
 *   ac-1 An HTML chart renders in the right panel and cannot access the parent origin
 *   ac-2 Artifact persists in MinIO and reopens from history (a session reopened later)
 *   ac-3 Code artifacts show syntax highlighting with copy/download
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const EMAIL = process.env.CATALYST_E2E_EMAIL ?? "";
const PASSWORD = process.env.CATALYST_E2E_PASSWORD ?? "";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";

async function signIn(page: Page, baseURL: string) {
  test.skip(!EMAIL || !PASSWORD, "CATALYST_E2E_EMAIL / CATALYST_E2E_PASSWORD not set");
  const resp = await page.request.post(`${API}/auth/login`, { data: { email: EMAIL, password: PASSWORD } });
  expect(resp.ok(), `login ${resp.status()}`).toBeTruthy();
  const { access_token } = (await resp.json()) as { access_token: string };
  await page.context().addCookies([{ name: "catalyst_token", value: access_token, domain: new URL(baseURL).hostname, path: "/", secure: true, sameSite: "Lax" }]);
  await page.addInitScript((ws: string) => {
    window.localStorage.setItem("foundry.agents.workspace", JSON.stringify(ws));
    window.localStorage.setItem("catalyst-theme", "dark");
  }, WORKSPACE);
  await page.setViewportSize({ width: 1600, height: 1000 }); // the panel is xl-only
}

async function openNewSession(page: Page) {
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/hibernated|awake|waking|no agent yet/, { timeout: 60_000 });
  await page.getByRole("button", { name: "New" }).click();
  await expect(page).toHaveURL(/session=/);
  await expect(page.getByLabel("Message")).toBeVisible({ timeout: 30_000 });
}

async function send(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test("ac-1: an HTML chart renders in the sandboxed panel and cannot reach the parent origin", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await openNewSession(page);
  await send(page, "Use the create_artifact tool with kind=html and title 'Namespace chart' to make a self-contained HTML bar chart (inline CSS/JS only, no external URLs) of three made-up namespaces with row counts 10, 20, 30. Include the text CHART-OK in the page body. Then say done.");
  const chip = page.locator('[data-role="artifact-chip"]').first();
  await expect(chip).toBeVisible({ timeout: 240_000 });
  const frame = page.frameLocator('[data-testid="artifact-frame"]');
  await expect(frame.locator("body")).toContainText("CHART-OK", { timeout: 60_000 });
  const iframe = page.getByTestId("artifact-frame");
  await expect(iframe).toHaveAttribute("sandbox", "allow-scripts allow-forms");
  // the frame is an opaque origin: touching the parent document throws, and its own origin is null
  const probe = await page.frames().find((f) => f.parentFrame() !== null)!.evaluate(() => {
    let parentAccess = "allowed";
    try { void window.parent.document.title; } catch (e) { parentAccess = `blocked:${(e as Error).name}`; }
    let cookies = "readable";
    try { void document.cookie; } catch (e) { cookies = `blocked:${(e as Error).name}`; }
    return { parentAccess, cookies, origin: window.origin, csp: document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.getAttribute("content") ?? "" };
  });
  expect(probe.parentAccess).toMatch(/^blocked:SecurityError/);
  expect(probe.cookies).toMatch(/^blocked:SecurityError/);
  expect(probe.origin).toBe("null");
  expect(probe.csp).toContain("default-src 'none'");
  await page.screenshot({ path: `${SHOTS}/artifacts-ac1-chart.png`, fullPage: true });
});

test("ac-2: an artifact from an earlier session reopens from history (body served from the record / MinIO)", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await openNewSession(page);
  const sessionUrl = page.url();
  await send(page, "Use the create_artifact tool with kind=markdown and title 'Reopen me' to create a short markdown note whose first line is '# REOPEN-OK'. Then say done.");
  await expect(page.locator('[data-role="artifact-chip"]').first()).toBeVisible({ timeout: 240_000 });
  await expect(page.getByTestId("artifact-code")).toContainText("REOPEN-OK", { timeout: 60_000 });
  // leave, come back later: the list and the body come from the record, not the live turn
  await page.goto("/agents");
  await expect(page.getByTestId("session-list")).toBeVisible({ timeout: 30_000 });
  await page.goto(sessionUrl);
  await expect(page.getByTestId("artifact-list")).toContainText("Reopen me", { timeout: 60_000 });
  await page.getByTestId("artifact-list").getByRole("button", { name: /Reopen me/ }).click();
  await expect(page.getByTestId("artifact-code")).toContainText("REOPEN-OK", { timeout: 60_000 });
  // the chip in the thread history opens the same artifact
  await page.locator('[data-role="artifact-chip"]').first().click();
  await expect(page.getByTestId("artifact-view")).toHaveAttribute("data-kind", "markdown");
  await page.screenshot({ path: `${SHOTS}/artifacts-ac2-reopened.png`, fullPage: true });
});

test("ac-3: a code artifact is highlighted and offers copy/download", async ({ page, baseURL, context }) => {
  await signIn(page, baseURL!);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openNewSession(page);
  await send(page, "Use the create_artifact tool with kind=code, language=sql and title 'Top namespaces' to create this exact SQL: select namespace, count(*) as n from catalyst.system.events group by namespace order by n desc limit 5 -- top five. Then say done.");
  await expect(page.locator('[data-role="artifact-chip"]').first()).toBeVisible({ timeout: 240_000 });
  const code = page.getByTestId("artifact-code");
  await expect(code).toContainText("select", { timeout: 60_000 });
  expect(await code.locator('[data-token="keyword"]').count()).toBeGreaterThan(3);
  expect(await code.locator('[data-token="comment"]').count()).toBeGreaterThan(0);
  const download = page.getByRole("link", { name: "Download" });
  await expect(download).toHaveAttribute("download", /\.sql$/);
  await expect(download).toHaveAttribute("href", /^data:text\/plain/);
  await page.getByRole("button", { name: "Copy" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  expect(clip).toContain("select namespace");
  await page.screenshot({ path: `${SHOTS}/artifacts-ac3-code.png`, fullPage: true });
});
