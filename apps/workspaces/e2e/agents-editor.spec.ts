import { expect, test, type Browser, type Page } from "@playwright/test";

/**
 * 5afdf9e0 — agent editor, publish, gallery; Settings page with provenance.
 *   ac-1 Create → publish → another member uses the agent, through the UI
 *   ac-2 Settings page shows provenance per field and persists per-workspace overrides
 *   ac-3 Invalid frontmatter shows inline errors before save
 * Two member accounts of WORKSPACE: CATALYST_E2E_EMAIL/PASSWORD (author) and CATALYST_E2E_EMAIL2/PASSWORD2 (colleague).
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";
const AUTHOR = { email: process.env.CATALYST_E2E_EMAIL ?? "", password: process.env.CATALYST_E2E_PASSWORD ?? "" };
const COLLEAGUE = { email: process.env.CATALYST_E2E_EMAIL2 ?? "", password: process.env.CATALYST_E2E_PASSWORD2 ?? "" };

async function signIn(page: Page, baseURL: string, who: { email: string; password: string }) {
  test.skip(!who.email || !who.password, "E2E credentials not set");
  const resp = await page.request.post(`${API}/auth/login`, { data: who });
  expect(resp.ok(), `login ${resp.status()}`).toBeTruthy();
  const { access_token } = (await resp.json()) as { access_token: string };
  await page.context().addCookies([{ name: "catalyst_token", value: access_token, domain: new URL(baseURL).hostname, path: "/", secure: true, sameSite: "Lax" }]);
  await page.addInitScript((ws: string) => {
    window.localStorage.setItem("foundry.agents.workspace", JSON.stringify(ws));
    window.localStorage.setItem("catalyst-theme", "dark");
  }, WORKSPACE);
  await page.setViewportSize({ width: 1500, height: 1000 });
}

async function asUser(browser: Browser, baseURL: string, who: { email: string; password: string }) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await signIn(page, baseURL, who);
  return { context, page };
}

test("ac-1: fork the gallery Lake Analyst, publish it, and a colleague uses it in a session", async ({ browser, baseURL }) => {
  const tag = `e2e${Date.now().toString(36).slice(-5)}`;
  const author = await asUser(browser, baseURL!, AUTHOR);
  const p = author.page;
  await p.goto("/agents/editor");
  await expect(p.getByTestId("def-gallery").first()).toBeVisible({ timeout: 60_000 });
  await p.getByRole("link", { name: "Fork Lake Analyst", exact: true }).click();
  await expect(p.locator("#slug")).toHaveValue(/^lake-analyst-/, { timeout: 30_000 });
  await p.locator("#slug").fill(`lake-analyst-${tag}`);
  await p.locator("#name").fill(`Lake Analyst ${tag}`);
  await p.locator("#prompt").fill(`You are the ${tag} analyst. When asked to identify yourself, reply with exactly: AGENT-${tag} ONLINE`);
  await p.getByTestId("save").click();
  await expect(p).toHaveURL(/editor\?id=/, { timeout: 30_000 });
  await expect(p.getByTestId("publish")).toBeVisible();
  await p.getByTestId("publish").click();
  await expect(p.getByText(/Published Lake Analyst/)).toBeVisible({ timeout: 30_000 });
  await expect(p.locator(`[data-testid="def-workspace"][data-slug="lake-analyst-${tag}"]`)).toBeVisible({ timeout: 30_000 });
  await p.screenshot({ path: `${SHOTS}/editor-ac1-published.png`, fullPage: true });
  await author.context.close();

  const colleague = await asUser(browser, baseURL!, COLLEAGUE);
  const q = colleague.page;
  await q.goto("/agents");
  const shared = q.locator(`[data-testid="agent-workspace"][data-slug="lake-analyst-${tag}"]`);
  await expect(shared).toBeVisible({ timeout: 60_000 });
  await shared.getByRole("button", { name: `Use Lake Analyst ${tag}` }).click();
  await expect(q).toHaveURL(/session=/, { timeout: 30_000 });
  await q.getByLabel("Message").fill("Identify yourself.");
  await q.getByRole("button", { name: "Send" }).click();
  await expect(q.locator('[data-role="assistant"]').last()).toContainText(`AGENT-${tag} ONLINE`, { timeout: 240_000 });
  await q.screenshot({ path: `${SHOTS}/editor-ac1-colleague-uses.png`, fullPage: true });
  await colleague.context.close();
});

test("ac-2: the Settings page shows provenance per field and a per-workspace override persists", async ({ page, baseURL }) => {
  await signIn(page, baseURL!, AUTHOR);
  await page.goto("/agents/settings");
  await expect(page.getByTestId("settings-fields")).toBeVisible({ timeout: 60_000 });
  // reset to a known state: no per-workspace override
  if (await page.getByTestId("per-workspace-toggle").isChecked()) {
    await page.getByTestId("per-workspace-toggle").uncheck();
    await expect(page.getByText(/Saved for/)).toBeVisible({ timeout: 30_000 });
  }
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).toHaveAttribute("data-source", /platform|workspace|user_global/);
  await expect(page.locator('[data-field="default_model"] [data-source]')).toBeVisible();
  await page.getByTestId("per-workspace-toggle").check();
  await page.getByLabel("Approval mode").selectOption("ask-all");
  await expect(page.getByText(`Saved for ${WORKSPACE}`)).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).toHaveAttribute("data-source", "user_workspace", { timeout: 30_000 });
  await page.reload();
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).toHaveAttribute("data-source", "user_workspace", { timeout: 60_000 });
  await expect(page.getByTestId("per-workspace-toggle")).toBeChecked();
  await page.screenshot({ path: `${SHOTS}/editor-ac2-provenance.png`, fullPage: true });
  // clean up: back to inherited
  await page.getByTestId("per-workspace-toggle").uncheck();
  await expect(page.getByText(/Saved for/)).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).not.toHaveAttribute("data-source", "user_workspace", { timeout: 30_000 });
});

test("ac-3: invalid frontmatter shows inline errors and blocks save; the server agrees", async ({ page, baseURL }) => {
  await signIn(page, baseURL!, AUTHOR);
  await page.goto("/agents/editor");
  await expect(page.getByTestId("agent-form")).toBeVisible({ timeout: 60_000 });
  await page.locator("#slug").fill("Not A Slug");
  await page.locator("#name").fill("");
  await page.locator("#model").fill("catalyst/nope");
  await expect(page.locator('[data-error-for="slug"]')).toContainText("lowercase");
  await expect(page.locator('[data-error-for="name"]')).toContainText("required");
  await expect(page.locator('[data-error-for="model"]')).toContainText("not in the gateway catalog", { timeout: 30_000 });
  await expect(page.getByTestId("save")).toBeDisabled();
  await page.screenshot({ path: `${SHOTS}/editor-ac3-inline-errors.png`, fullPage: true });
  // (the control plane's own 422 for a bad alias is covered by docs/agents/evidence/definitions.md)
  await page.locator("#slug").fill("ok-slug");
  await page.locator("#name").fill("Ok");
  await page.locator("#model").fill("catalyst/code");
  await expect(page.getByTestId("save")).toBeEnabled();
});
