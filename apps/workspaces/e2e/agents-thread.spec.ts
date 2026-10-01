import { expect, test, type Page } from "@playwright/test";

/**
 * 0c3c9b67 — assistant-ui Thread, through the browser against the live cluster.
 *   ac-1 Streaming text appears incrementally; tool calls render with args summary and risk
 *   ac-2 Approval card allow/deny resumes or ends the turn; remember creates a rule
 *   ac-3 Reconnect after a dropped SSE resumes the live turn without duplicating messages
 * Preconditions: member account with a pod in WORKSPACE (any state); no user tool_rules for
 * the `write` tool (ac-2 asserts the first write prompts).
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

test("ac-1: text streams incrementally and a tool call renders with args summary and risk badge", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await openNewSession(page);
  await send(page, "Use the catalyst MCP list_namespaces tool, then write three short sentences about what you found. Do not run SQL.");
  const assistant = page.locator('[data-role="assistant"]').last();
  await expect(assistant).toBeVisible({ timeout: 200_000 });
  // the tool card appears with the read-only risk badge and its args
  const tool = page.locator('[data-role="tool"][data-tool="mcp__catalyst__list_namespaces"]');
  await expect(tool).toBeVisible({ timeout: 200_000 });
  await expect(tool).toContainText("read-only");
  // incremental text: the assistant text grows while the turn runs
  const lengths: number[] = [];
  await expect.poll(async () => {
    const t = (await assistant.textContent()) ?? "";
    lengths.push(t.length);
    return page.getByTestId("usage-footer").isVisible();
  }, { timeout: 200_000, intervals: [250] }).toBe(true);
  expect(new Set(lengths).size).toBeGreaterThan(2);
  await expect(page.getByTestId("usage-footer")).toContainText(/last turn completed · \d+→\d+ tokens/);
  await page.screenshot({ path: `${SHOTS}/thread-ac1-tool-and-stream.png`, fullPage: true });
});

test("ac-2: approval card — deny ends the call, allow+remember creates a rule so the next call runs unprompted", async ({ page, baseURL }) => {
  await signIn(page, baseURL!);
  await openNewSession(page);
  await send(page, "Use the write tool to create /home/workspace/thread-probe.txt containing the word probe. Then confirm in one sentence.");
  const card = page.locator('[data-role="approval"]').first();
  await expect(card).toBeVisible({ timeout: 200_000 });
  await expect(card).toHaveAttribute("data-status", "pending");
  await expect(card).toContainText("write");
  await page.screenshot({ path: `${SHOTS}/thread-ac2-approval-pending.png`, fullPage: true });
  await card.getByRole("button", { name: "Deny" }).click();
  await expect(card).toHaveAttribute("data-status", "denied", { timeout: 60_000 });
  await expect(page.getByTestId("usage-footer")).toBeVisible({ timeout: 200_000 });

  // second turn: approve and remember → rule; third turn: unprompted
  await send(page, "Try again: use the write tool to create /home/workspace/thread-probe.txt containing the word probe.");
  const card2 = page.locator('[data-role="approval"][data-status="pending"]').first();
  await expect(card2).toBeVisible({ timeout: 200_000 });
  await card2.getByLabel(/approve and remember/).check();
  await card2.getByRole("button", { name: "Allow" }).click();
  await expect(page.locator('[data-role="approval"][data-status="allowed"]')).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByTestId("usage-footer")).toContainText("last turn completed", { timeout: 200_000 });
  const approvalsBefore = await page.locator('[data-role="approval"]').count();
  const assistantsBefore = await page.locator('[data-role="assistant"]').count();
  await send(page, "Use the write tool once more to overwrite /home/workspace/thread-probe.txt with the word remembered.");
  await expect(page.locator('[data-role="assistant"]')).toHaveCount(assistantsBefore + 1, { timeout: 60_000 });
  const third = page.locator('[data-role="assistant"]').last();
  await expect(third.locator('[data-role="tool"][data-tool="write"]')).toBeVisible({ timeout: 200_000 });
  await expect(third.locator('[data-role="turn"]')).toContainText("turn completed", { timeout: 200_000 });
  await expect(page.getByTestId("running")).toHaveCount(0);
  expect(await page.locator('[data-role="approval"]').count()).toBe(approvalsBefore); // no new prompt
  expect(await third.locator('[data-role="approval"]').count()).toBe(0);
  await page.screenshot({ path: `${SHOTS}/thread-ac2-remembered.png`, fullPage: true });
});

test("ac-3: a dropped SSE mid-turn resumes from the record without duplicating messages", async ({ page, baseURL, context }) => {
  await signIn(page, baseURL!);
  await openNewSession(page);
  await send(page, "Write a numbered list of 12 one-line facts about Apache Iceberg. Finish with the exact line: END OF LIST");
  await expect(page.getByTestId("running")).toBeVisible({ timeout: 200_000 });
  // cut the live stream: offline for a few seconds while the pod keeps working
  await context.setOffline(true);
  await page.waitForTimeout(4_000);
  await context.setOffline(false);
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("END OF LIST", { timeout: 240_000 });
  await expect(page.getByTestId("usage-footer")).toContainText("last turn completed", { timeout: 60_000 });
  const html = (await page.locator('[data-role="assistant"]').last().textContent()) ?? "";
  expect(html.split("END OF LIST").length - 1).toBe(1);
  expect(await page.locator('[data-role="user"]').count()).toBe(1);
  expect(await page.locator('[data-role="assistant"]').count()).toBe(1);
  await page.screenshot({ path: `${SHOTS}/thread-ac3-resumed.png`, fullPage: true });
  // the record agrees: reload shows the same single exchange
  await page.reload();
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("END OF LIST", { timeout: 60_000 });
  expect(await page.locator('[data-role="assistant"]').count()).toBe(1);
});
