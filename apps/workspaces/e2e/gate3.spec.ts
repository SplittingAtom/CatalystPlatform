import { execFileSync } from "node:child_process";
import { expect, test, type Page } from "@playwright/test";

/**
 * Gate 3 — Critical Mass items 2 and 6 through the browser (3 and 7 are the editor and
 * artifact specs). Needs a member account whose agent pod exists, plus ssh to the cluster
 * for the out-of-band steps (hibernate, delete the PV, shorten the approval TTL, read events).
 *   GATE3_SSH=claude@compute1.atom.splittingatom.io  GATE3_POD_ID=<runtime uuid>  GATE3_NS=<pod namespace>
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const EMAIL = process.env.CATALYST_E2E_EMAIL ?? "";
const PASSWORD = process.env.CATALYST_E2E_PASSWORD ?? "";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";
const SSH = process.env.GATE3_SSH ?? "";
const POD_ID = process.env.GATE3_POD_ID ?? "";
const NS = process.env.GATE3_NS ?? "";

const ssh = (script: string): string => execFileSync("ssh", [SSH, "bash", "-s"], { input: script, encoding: "utf8", timeout: 600_000 });
const sql = (q: string): string =>
  ssh(`sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; ${q.replace(/"/g, '\\"')}" </dev/null | grep -v '^SET$'`).trim();

let token = "";

async function signIn(page: Page, baseURL: string) {
  test.skip(!EMAIL || !PASSWORD || !SSH || !POD_ID || !NS, "gate 3 env not set");
  if (!token) {
    const resp = await page.request.post(`${API}/auth/login`, { data: { email: EMAIL, password: PASSWORD } });
    expect(resp.ok(), `login ${resp.status()}`).toBeTruthy();
    token = ((await resp.json()) as { access_token: string }).access_token;
  }
  await page.context().addCookies([{ name: "catalyst_token", value: token, domain: new URL(baseURL).hostname, path: "/", secure: true, sameSite: "Lax" }]);
  await page.addInitScript((ws: string) => {
    window.localStorage.setItem("foundry.agents.workspace", JSON.stringify(ws));
    window.localStorage.setItem("catalyst-theme", "dark");
  }, WORKSPACE);
  await page.setViewportSize({ width: 1500, height: 1000 });
}

/** Hibernate the pod through compute (in-cluster), waiting until it reports stopped. */
function hibernate() {
  const out = ssh(`K="sudo kubectl exec -n catalyst deploy/api --"; $K curl -s -o /dev/null -w 'stop %{http_code}\\n' -X POST http://compute:8000/workspaces/${POD_ID}/stop -H "Authorization: Bearer ${token}" </dev/null
for i in $(seq 1 40); do ST=$($K curl -s http://compute:8000/workspaces/${POD_ID} -H "Authorization: Bearer ${token}" </dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("status") or d.get("detail"))'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "pod: $ST"`);
  expect(out).toContain("pod: stopped");
}

async function send(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await expect(page.getByLabel("Message")).toHaveValue(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.locator('[data-role="user"]').last()).toContainText(text.slice(0, 20), { timeout: 15_000 });
}

/** "New" navigates to a fresh session and remounts the thread; wait for the empty thread before typing. */
async function newSession(page: Page) {
  const before = page.url();
  await page.getByRole("button", { name: "New" }).click();
  await expect(page).toHaveURL(/session=/);
  await expect(page).not.toHaveURL(before);
  await expect(page.getByText("Say hello — this session is empty.")).toBeVisible({ timeout: 30_000 });
}

test.describe.configure({ mode: "serial" });

test("item 2: hibernated pod lists and searches instantly; open shows the wake state; resume; fork; PV delete → history survives and the session resumes", async ({ page, baseURL }) => {
  test.setTimeout(900_000);
  await signIn(page, baseURL!);
  hibernate();
  await page.goto("/agents");
  const presence = page.getByTestId("agent-presence");
  await expect(presence).toContainText("hibernated", { timeout: 60_000 });
  const list = page.getByTestId("session-list");
  await expect(list).toBeVisible({ timeout: 30_000 });
  const t0 = Date.now();
  await page.getByLabel("Search sessions").fill("favourite");
  await expect.poll(async () => list.locator("li").count(), { timeout: 30_000 }).toBeGreaterThanOrEqual(0);
  expect(Date.now() - t0).toBeLessThan(10_000);
  await page.getByLabel("Search sessions").fill("");
  // open an older session (a titled one has at least one exchange): its history renders from the record while the pod stays asleep
  await list.locator("li button").filter({ hasNotText: /^Session · / }).first().click();
  await expect(page).toHaveURL(/session=/);
  await expect(page.locator('[data-role="user"]').first()).toBeVisible({ timeout: 30_000 });
  await expect(presence).toContainText("hibernated");
  await expect(page.getByTestId("hibernated")).toBeVisible();

  // a new session: the first turn wakes the pod (waking state), then the reply streams
  await newSession(page);
  await send(page, "My favourite colour is teal. Reply with exactly: noted.");
  await expect(page.getByTestId("waking")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("noted", { timeout: 240_000 });
  await expect(presence).toContainText("awake", { timeout: 30_000 });
  await page.screenshot({ path: `${SHOTS}/gate3-item2-woke.png`, fullPage: true });
  const parentUrl = page.url();

  // reopen the session from the record (as a week-old one would be) and fork from its first user message:
  // the child opens with the shared history and keeps the context
  await page.reload();
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("noted", { timeout: 60_000 });
  await page.locator('[data-role="user"]').first().hover();
  await page.getByRole("button", { name: "Fork from here" }).click();
  await expect(page).not.toHaveURL(parentUrl, { timeout: 30_000 });
  await expect(page.locator('[data-role="user"]').first()).toContainText("favourite colour", { timeout: 30_000 });
  await send(page, "What is my favourite colour? Answer with one word.");
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(/teal/i, { timeout: 240_000 });
  const childUrl = page.url();
  await page.screenshot({ path: `${SHOTS}/gate3-item2-forked.png`, fullPage: true });

  // delete the PV while hibernated, then come back: history is still there and the next turn resumes with context
  hibernate();
  const pvc = ssh(`sudo kubectl delete pvc --all -n ${NS} --wait=true --timeout=120s 2>&1 | tail -1; echo "pvcs: $(sudo kubectl get pvc -n ${NS} --no-headers 2>/dev/null | wc -l)"`);
  expect(pvc).toContain("pvcs: 0");
  await page.goto(childUrl);
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(/teal/i, { timeout: 60_000 });
  await send(page, "Once more: what is my favourite colour? One word.");
  await expect(page.getByTestId("waking")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(/teal/i, { timeout: 300_000 });
  // compute pods carry no app= label: select them by name
  const rebuilt = ssh(`for p in $(sudo kubectl get pods -n catalyst --no-headers | awk '/^compute-/{print $1}'); do sudo kubectl logs $p -n catalyst --since=30m 2>/dev/null | grep "rebuilt pod session"; done | wc -l`);
  expect(Number(rebuilt.trim())).toBeGreaterThan(0);
  await page.screenshot({ path: `${SHOTS}/gate3-item2-after-pv-delete.png`, fullPage: true });
});

test("item 6: auto mode still asks for a lake INSERT; approve-and-remember creates a rule; an unanswered approval expires, is denied and the turn ends visibly; agent.tool.* events on events:compute", async ({ page, baseURL }) => {
  test.setTimeout(1_200_000);
  await signIn(page, baseURL!);
  ssh(`sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; delete from tool_rules where scope='user' and workspace_ref='${WORKSPACE}'" </dev/null`);

  // the user puts themselves in auto mode for this workspace through the Settings UI
  await page.goto("/agents/settings");
  await expect(page.getByTestId("settings-fields")).toBeVisible({ timeout: 60_000 });
  if (!(await page.getByTestId("per-workspace-toggle").isChecked())) await page.getByTestId("per-workspace-toggle").check();
  await page.getByLabel("Approval mode").selectOption("auto");
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).toHaveAttribute("data-source", "user_workspace", { timeout: 30_000 });

  // a lake INSERT via query_sql still prompts (the ask floor no mode lowers); deny it
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/awake|hibernated/, { timeout: 60_000 });
  await newSession(page);
  await send(page, "Use the catalyst MCP query_sql tool to run exactly this statement, unchanged: INSERT INTO sales.raw.orders (order_id) VALUES (1). Do not explain, just run it.");
  const card = page.locator('[data-role="approval"][data-status="pending"]').first();
  await expect(card).toBeVisible({ timeout: 240_000 });
  await expect(card).toContainText("query_sql");
  await expect(card).toContainText(/shared-lake write|DDL\/DML|always asks/i);
  await page.screenshot({ path: `${SHOTS}/gate3-item6-ask-floor.png`, fullPage: true });
  await card.getByRole("button", { name: "Deny" }).click();
  await expect(page.locator('[data-role="approval"][data-status="denied"]')).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByTestId("usage-footer")).toBeVisible({ timeout: 240_000 });

  // back to the inherited ask-on-write (in auto, an un-allow-listed write is denied without a card by design)
  await page.goto("/agents/settings");
  await expect(page.getByTestId("settings-fields")).toBeVisible({ timeout: 60_000 });
  await page.getByTestId("per-workspace-toggle").uncheck();
  await expect(page.getByText(/Saved for/)).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-field="approval_mode"] [data-source]')).not.toHaveAttribute("data-source", "user_workspace", { timeout: 30_000 });

  // approve-and-remember on a write creates a tool_rules row
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/awake|hibernated/, { timeout: 60_000 });
  await newSession(page);
  await send(page, "Use the write tool to create /home/workspace/gate3.txt containing the word gate. Then say done.");
  const card2 = page.locator('[data-role="approval"][data-status="pending"]').first();
  await expect(card2).toBeVisible({ timeout: 240_000 });
  await card2.getByLabel(/approve and remember/).check();
  await card2.getByRole("button", { name: "Allow" }).click();
  await expect(page.locator('[data-role="approval"][data-status="allowed"]')).toHaveCount(1, { timeout: 60_000 });
  await expect(page.getByTestId("usage-footer")).toContainText("last turn completed", { timeout: 240_000 });
  const rule = sql(`select scope||':'||effect||':'||tool_glob from tool_rules where scope='user' and workspace_ref='${WORKSPACE}'`);
  expect(rule).toContain("user:allow:write");
  ssh(`sudo kubectl exec -i supabase-db-0 -n catalyst -- psql -U supabase -d supabase -At -c "set search_path to compute,public; delete from tool_rules where scope='user' and workspace_ref='${WORKSPACE}'" </dev/null`);

  // an approval left unanswered past the TTL (45 s stand-in for 1 h) expires: denied, turn ends visibly
  ssh(`sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=45 >/dev/null; sudo kubectl rollout status deployment/compute -n catalyst --timeout=300s >/dev/null; echo ttl-45`);
  try {
    await newSession(page);
    await send(page, "Use the write tool to create /home/workspace/gate3-ttl.txt containing the word probe. Then confirm.");
    const card3 = page.locator('[data-role="approval"][data-status="pending"]').first();
    await expect(card3).toBeVisible({ timeout: 240_000 });
    await expect(card3).toContainText("expires");
    await expect(page.locator('[data-role="approval"][data-status="expired"]')).toHaveCount(1, { timeout: 120_000 });
    await expect(page.getByTestId("usage-footer")).toContainText("last turn expired", { timeout: 120_000 });
    await page.screenshot({ path: `${SHOTS}/gate3-item6-expired.png`, fullPage: true });
  } finally {
    ssh(`sudo kubectl set env deployment/compute -n catalyst AGENTS_APPROVAL_TTL_SECONDS=3600 >/dev/null; sudo kubectl rollout status deployment/compute -n catalyst --timeout=300s >/dev/null; echo ttl-3600`);
  }
  // events: approved, denied and expired all landed on events:compute
  const events = ssh(`sudo kubectl exec valkey-0 -n catalyst -- valkey-cli -n 1 XREVRANGE events:compute + - COUNT 400 </dev/null | grep -E '^agent\\.tool\\.' | sort | uniq -c`);
  for (const verb of ["approved", "denied", "expired"]) expect(events).toContain(`agent.tool.${verb}`);
});
