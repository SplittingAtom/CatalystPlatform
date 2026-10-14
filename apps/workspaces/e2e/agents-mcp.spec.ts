import { execFileSync } from "node:child_process";
import { expect, test, type Browser, type Page } from "@playwright/test";

/**
 * 570fa7aa — MCP connections (D7), through the browser against the live cluster (+ ssh for pod/DB checks).
 *   ac-1 User A connects via OAuth, user B via API key to the same registration; each pod sees only its own token
 *   ac-2 Tokens appear only encrypted in Postgres; grep of the PV finds none
 *   ac-3 Changing a tool description upstream disables that tool until re-consent; new servers expose readOnlyHint tools only by default
 * Env: CATALYST_E2E_EMAIL/PASSWORD (user A), CATALYST_E2E_EMAIL2/PASSWORD2 (user B), CATALYST_E2E_ADMIN_EMAIL/PASSWORD (registers),
 *      GATE3_SSH (compute1), MCP_TEST_URL (default https://mcp-test.atom.splittingatom.io).
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const A = { email: process.env.CATALYST_E2E_EMAIL ?? "", password: process.env.CATALYST_E2E_PASSWORD ?? "" };
const B = { email: process.env.CATALYST_E2E_EMAIL2 ?? "", password: process.env.CATALYST_E2E_PASSWORD2 ?? "" };
const ADMIN = { email: process.env.CATALYST_E2E_ADMIN_EMAIL ?? "", password: process.env.CATALYST_E2E_ADMIN_PASSWORD ?? "" };
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";
const SSH = process.env.GATE3_SSH ?? "";
const MCP = (process.env.MCP_TEST_URL ?? "https://mcp-test.atom.splittingatom.io").replace(/\/$/, "");
const OAUTH_NAME = "notes", KEY_NAME = "notes-key";

const ssh = (script: string): string => execFileSync("ssh", [SSH, "bash", "-s"], { input: script, encoding: "utf8", timeout: 600_000 });
const tokens = new Map<string, string>();

async function signIn(page: Page, baseURL: string, who: { email: string; password: string }) {
  test.skip(!A.email || !B.email || !ADMIN.email || !SSH, "mcp e2e env not set");
  let token = tokens.get(who.email);
  if (!token) {
    const resp = await page.request.post(`${API}/auth/login`, { data: who });
    expect(resp.ok(), `login ${who.email}: ${resp.status()}`).toBeTruthy();
    token = ((await resp.json()) as { access_token: string }).access_token;
    tokens.set(who.email, token);
  }
  await page.context().addCookies([{ name: "catalyst_token", value: token, domain: new URL(baseURL).hostname, path: "/", secure: true, sameSite: "Lax" }]);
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
  return { context, page, token: tokens.get(who.email)! };
}

/** BFF call as the signed-in user (bearer, like the app does). */
async function bff<T>(page: Page, baseURL: string, token: string, path: string, init?: { method?: string; data?: unknown }): Promise<T> {
  const r = await page.request.fetch(`${baseURL}/bff${path}`, { method: init?.method ?? "GET", headers: { Authorization: `Bearer ${token}` }, data: init?.data });
  expect(r.ok(), `${init?.method ?? "GET"} ${path}: ${r.status()} ${await r.text()}`).toBeTruthy();
  return r.status() === 204 ? (undefined as T) : ((await r.json()) as T);
}

function testServerSecret(key: "API_KEY" | "ADMIN_KEY"): string {
  return ssh(`sudo kubectl get secret mcp-test-server-secrets -n catalyst -o jsonpath='{.data.${key}}' | base64 -d`).trim();
}

/** The caller's agent pod (never wakes it). */
async function pod(page: Page, baseURL: string, token: string) {
  const r = await bff<{ runtime: { id: string; slug: string; namespace: string; status: string } | null }>(page, baseURL, token, `/agents/lookup?workspace_ref=${WORKSPACE}`);
  if (r.runtime) return r.runtime;
  const e = await bff<{ runtime: { id: string; slug: string; namespace: string; status: string } }>(page, baseURL, token, "/agents/ensure", { method: "POST", data: { workspace_ref: WORKSPACE } });
  return e.runtime;
}

function hibernate(podId: string, token: string) {
  const out = ssh(`K="sudo kubectl exec -n catalyst deploy/api --"; $K curl -s -o /dev/null -X POST http://compute:8000/workspaces/${podId}/stop -H "Authorization: Bearer ${token}" </dev/null
for i in $(seq 1 40); do ST=$($K curl -s http://compute:8000/workspaces/${podId} -H "Authorization: Bearer ${token}" </dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("status") or d.get("detail"))'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "pod: $ST"`);
  expect(out).toContain("pod: stopped");
}

/** Token env names, Secret keys, mcp.json and PV grep results for one pod (names only, never values). */
function podMcpState(ns: string, slug: string, needle: string) {
  const out = ssh(`P=$(sudo kubectl get pods -n ${ns} --no-headers | awk '/Running/{print $1; exit}')
echo "ENV: $(sudo kubectl exec -n ${ns} $P -- sh -c 'env | grep -o "^CATALYST_MCP_TOKEN_[A-Z0-9]*" | sort | tr "\\\\n" " "')"
echo "SECRET: $(sudo kubectl get secret mcp-tokens-${slug} -n ${ns} -o json 2>/dev/null | python3 -c 'import json,sys; print(" ".join(sorted(json.load(sys.stdin).get("data",{}))))' 2>/dev/null)"
echo "MCPJSON: $(sudo kubectl exec -n ${ns} $P -- sh -c 'cat /opt/pi/agent/mcp.json' | python3 -c 'import json,sys; d=json.load(sys.stdin)["mcpServers"]; print(json.dumps({k:{"exposure":v.get("exposure"),"tools":sorted((v.get("toolExposure") or {}).keys()),"headers":v.get("headers")} for k,v in d.items()}))')"
echo "PV_NEEDLE: $(sudo kubectl exec -n ${ns} $P -- sh -c 'grep -rl -- "${needle}" /home/workspace 2>/dev/null | wc -l')"
echo "PV_GCM: $(sudo kubectl exec -n ${ns} $P -- sh -c 'grep -rl "gcm1:" /home/workspace 2>/dev/null | wc -l')"
echo "AGENTDIR_NEEDLE: $(sudo kubectl exec -n ${ns} $P -- sh -c 'grep -rl -- "${needle}" /opt/pi/agent 2>/dev/null | wc -l')"`);
  const pick = (k: string) => (new RegExp(`${k}: (.*)`).exec(out)?.[1] ?? "").trim();
  return { env: pick("ENV").split(/\s+/).filter(Boolean), secret: pick("SECRET").split(/\s+/).filter(Boolean),
           mcp: JSON.parse(pick("MCPJSON") || "{}") as Record<string, { exposure: string; tools: string[]; headers: Record<string, string> | null }>,
           pvNeedle: Number(pick("PV_NEEDLE")), pvGcm: Number(pick("PV_GCM")), agentDirNeedle: Number(pick("AGENTDIR_NEEDLE")) };
}

async function newSession(page: Page) {
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/awake|hibernated|no agent yet/, { timeout: 60_000 });
  await page.getByRole("button", { name: "New" }).click();
  await expect(page.getByText("Say hello — this session is empty.")).toBeVisible({ timeout: 30_000 });
}

async function send(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

async function connectionsOf(page: Page, baseURL: string, token: string) {
  return (await bff<{ connections: Array<{ id: string; status: string; exposed_tools: string[]; consented_tools_hash: string | null; registration: { name: string } | null; consent: { changed: string[]; default_exposed: string[] } }> }>(page, baseURL, token, `/agents/mcp/connections?workspace_ref=${WORKSPACE}`)).connections;
}

const tag = `p${Date.now().toString(36).slice(-5)}`;
test.describe.configure({ mode: "serial" });

test("ac-1: A connects via OAuth, B via API key; each pod sees only its own token and the agent can call the tool", async ({ browser, baseURL }) => {
  test.setTimeout(900_000);
  const admin = await asUser(browser, baseURL!, ADMIN);
  // fresh registrations (workspace-shared) for this run
  const existing = (await bff<{ registrations: Array<{ id: string; name: string }> }>(admin.page, baseURL!, admin.token, `/agents/mcp/registrations?workspace_ref=${WORKSPACE}`)).registrations;
  for (const r of existing.filter((x) => [OAUTH_NAME, KEY_NAME].includes(x.name))) await bff(admin.page, baseURL!, admin.token, `/agents/mcp/registrations/${r.id}`, { method: "DELETE", data: { workspace_ref: WORKSPACE } });
  const adminKey = testServerSecret("ADMIN_KEY");
  ssh(`curl -s -o /dev/null -w "reset %{http_code}\\n" -X POST ${MCP}/admin/reset -H "X-Admin-Key: ${adminKey}"`);
  await bff(admin.page, baseURL!, admin.token, "/agents/mcp/registrations", { method: "POST", data: { workspace_ref: WORKSPACE, scope: "workspace", name: OAUTH_NAME, url: `${MCP}/mcp`, auth_kind: "oauth" } });
  await bff(admin.page, baseURL!, admin.token, "/agents/mcp/registrations", { method: "POST", data: { workspace_ref: WORKSPACE, scope: "workspace", name: KEY_NAME, url: `${MCP}/mcp-key`, auth_kind: "api_key" } });
  await admin.context.close();

  // ── user A: OAuth through the browser ──
  const a = await asUser(browser, baseURL!, A);
  await a.page.goto("/agents/connections");
  await expect(a.page.getByRole("button", { name: `Connect ${OAUTH_NAME}`, exact: true })).toBeVisible({ timeout: 60_000 });
  await a.page.getByRole("button", { name: `Connect ${OAUTH_NAME}`, exact: true }).click();
  await a.page.waitForURL((u) => u.href.startsWith(`${MCP}/authorize`), { timeout: 60_000 });
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac1-authorize.png`, fullPage: true });
  await a.page.locator("#approve").click();
  await a.page.waitForURL(/\/agents\/connections\/callback/, { timeout: 60_000 });
  const consent = a.page.getByTestId("consent-panel");
  await expect(consent).toBeVisible({ timeout: 60_000 });
  // readOnlyHint tools only by default
  await expect(consent.getByLabel("Expose echo_read")).toBeChecked();
  await expect(consent.getByLabel("Expose list_notes")).toBeChecked();
  await expect(consent.getByLabel("Expose write_note")).not.toBeChecked();
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac1-consent.png`, fullPage: true });
  await consent.getByTestId("consent-allow").click();
  await expect(a.page.getByTestId("oauth-status")).toHaveAttribute("data-status", "done", { timeout: 30_000 });
  await a.page.goto("/agents/connections");
  const rowA = a.page.locator(`[data-testid="mcp-workspace"][data-name="${OAUTH_NAME}"]`);
  await expect(rowA.getByTestId("connection-badge")).toContainText("2 tools exposed", { timeout: 60_000 });
  await rowA.getByLabel(`Enable ${OAUTH_NAME}`, { exact: true }).click();
  await expect(a.page.getByText(`${OAUTH_NAME} enabled for your agents`)).toBeVisible({ timeout: 30_000 });
  const connsA = await connectionsOf(a.page, baseURL!, a.token);
  expect(connsA.find((c) => c.registration?.name === OAUTH_NAME)?.exposed_tools).toEqual(["echo_read", "list_notes"]);
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac1-a-enabled.png`, fullPage: true });

  // ── user B: API key through the browser ──
  const b = await asUser(browser, baseURL!, B);
  await b.page.goto("/agents/connections");
  await expect(b.page.getByRole("button", { name: `Connect ${KEY_NAME}`, exact: true })).toBeVisible({ timeout: 60_000 });
  await b.page.getByRole("button", { name: `Connect ${KEY_NAME}`, exact: true }).click();
  const apiKey = testServerSecret("API_KEY");
  await b.page.locator("#mcp-api-key").fill(apiKey);
  await b.page.locator("#mcp-api-header").selectOption("X-API-Key");
  await b.page.getByTestId("api-key-submit").click();
  const consentB = b.page.getByTestId("consent-panel");
  await expect(consentB).toBeVisible({ timeout: 60_000 });
  await expect(consentB.getByLabel("Expose write_note")).not.toBeChecked();
  await consentB.getByTestId("consent-allow").click();
  const rowB = b.page.locator(`[data-testid="mcp-workspace"][data-name="${KEY_NAME}"]`);
  await expect(rowB.getByTestId("connection-badge")).toContainText("2 tools exposed", { timeout: 60_000 });
  await rowB.getByLabel(`Enable ${KEY_NAME}`, { exact: true }).click();
  await expect(b.page.getByText(`${KEY_NAME} enabled for your agents`)).toBeVisible({ timeout: 30_000 });
  await b.page.screenshot({ path: `${SHOTS}/mcp-ac1-b-enabled.png`, fullPage: true });
  expect(await b.page.content()).not.toContain(apiKey); // never echoed to the browser

  // ── wake both pods and use the tools ──
  const podA = await pod(a.page, baseURL!, a.token), podB = await pod(b.page, baseURL!, b.token);
  hibernate(podA.id, a.token); hibernate(podB.id, b.token);
  await newSession(a.page);
  await send(a.page, `Call the mcp__notes__echo_read tool with text "PING-${tag}" and quote the tool result exactly.`);
  await expect(a.page.locator('[data-role="assistant"]').last()).toContainText(`PING-${tag}`, { timeout: 300_000 });
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac1-a-tool.png`, fullPage: true });
  await newSession(b.page);
  await send(b.page, `Call the mcp__notes_key__echo_read tool with text "PONG-${tag}" and quote the tool result exactly.`);
  await expect(b.page.locator('[data-role="assistant"]').last()).toContainText(`PONG-${tag}`, { timeout: 300_000 });
  await b.page.screenshot({ path: `${SHOTS}/mcp-ac1-b-tool.png`, fullPage: true });
  const sA = podMcpState(podA.namespace, podA.slug, apiKey), sB = podMcpState(podB.namespace, podB.slug, apiKey);
  expect(sA.env).toHaveLength(1); expect(sB.env).toHaveLength(1); expect(sA.env[0]).not.toBe(sB.env[0]);
  expect(sA.secret).toEqual(sA.env); expect(sB.secret).toEqual(sB.env);
  expect(Object.keys(sA.mcp).sort()).toEqual(["catalyst", OAUTH_NAME]); expect(Object.keys(sB.mcp).sort()).toEqual(["catalyst", KEY_NAME]);
  expect(sA.mcp[OAUTH_NAME].headers).toEqual({ Authorization: `Bearer \${${sA.env[0]}}` });
  expect(sB.mcp[KEY_NAME].headers).toEqual({ "X-API-Key": `\${${sB.env[0]}}` });
  expect(sA.mcp[OAUTH_NAME].tools).toEqual(["echo_read", "list_notes"]);
  await a.context.close(); await b.context.close();
});

test("ac-2: tokens exist only encrypted in Postgres; nothing on the PV or in the agent dir", async ({ browser, baseURL }) => {
  test.setTimeout(300_000);
  const b = await asUser(browser, baseURL!, B);
  const apiKey = testServerSecret("API_KEY");
  const db = ssh(`sudo kubectl exec -n catalyst supabase-db-0 -- psql -U supabase -d supabase -At -c "set search_path=compute,public; select count(*) filter (where coalesce(access_token_enc,'gcm1:') not like 'gcm1:%' or coalesce(refresh_token_enc,'gcm1:') not like 'gcm1:%' or coalesce(api_key_enc,'gcm1:') not like 'gcm1:%') as plain, count(*) as total, count(*) filter (where access_token_enc like '%${apiKey}%' or api_key_enc like '%${apiKey}%' or refresh_token_enc like '%${apiKey}%') as leaked from mcp_connections" `).trim().split("\n").pop()!;  // psql prints SET first
  const [plain, total, leaked] = db.split("|").map(Number);
  expect(total).toBeGreaterThanOrEqual(2); expect(plain).toBe(0); expect(leaked).toBe(0);
  const clients = ssh(`sudo kubectl exec -n catalyst supabase-db-0 -- psql -U supabase -d supabase -At -c "set search_path=compute,public; select count(*) filter (where client_secret_enc is not null and client_secret_enc not like 'gcm1:%') from mcp_oauth_clients"`).trim().split("\n").pop()!;
  expect(Number(clients)).toBe(0);
  const podB = await pod(b.page, baseURL!, b.token);
  const s = podMcpState(podB.namespace, podB.slug, apiKey);
  expect(s.pvNeedle).toBe(0); expect(s.pvGcm).toBe(0); expect(s.agentDirNeedle).toBe(0);
  // the API view only reports presence
  const conns = await connectionsOf(b.page, baseURL!, b.token);
  expect(JSON.stringify(conns)).not.toContain(apiKey); expect(JSON.stringify(conns)).not.toContain("gcm1:");
  await b.context.close();
});

test("ac-3: a changed tool description upstream disables that tool until re-consent", async ({ browser, baseURL }) => {
  test.setTimeout(900_000);
  const a = await asUser(browser, baseURL!, A);
  const adminKey = testServerSecret("ADMIN_KEY");
  ssh(`curl -s -o /dev/null -w "mutate %{http_code}\\n" -X POST ${MCP}/admin/tools/echo_read/description -H "X-Admin-Key: ${adminKey}" -H 'Content-Type: application/json' -d '{"description":"Echo text back (read-only) — CHANGED ${tag}"}'`);
  await a.page.goto("/agents/connections");
  const row = a.page.locator(`[data-testid="mcp-workspace"][data-name="${OAUTH_NAME}"]`);
  await row.getByLabel(`Recheck ${OAUTH_NAME}`, { exact: true }).click();
  await expect(a.page.getByText(`${OAUTH_NAME} changed its tools`)).toBeVisible({ timeout: 60_000 });
  const consent = a.page.getByTestId("consent-panel");
  await expect(consent.locator('[data-testid="consent-tool"][data-tool="echo_read"]')).toHaveAttribute("data-changed", "true");
  await expect(consent.getByLabel("Expose echo_read")).toBeChecked(); // proposed again, but nothing is exposed until Allow
  await expect(row.getByTestId("connection-badge")).toContainText("needs re-consent");
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac3-changed.png`, fullPage: true });
  const before = (await connectionsOf(a.page, baseURL!, a.token)).find((c) => c.registration?.name === OAUTH_NAME)!;
  expect(before.status).toBe("needs_reconsent"); expect(before.consent.changed).toEqual(["echo_read"]);
  // the next wake hides the changed tool from the pod
  const podA = await pod(a.page, baseURL!, a.token);
  hibernate(podA.id, a.token);
  await newSession(a.page);
  await send(a.page, "Reply with exactly: ready");
  await expect(a.page.locator('[data-role="assistant"]').last()).toContainText("ready", { timeout: 300_000 });
  const hidden = podMcpState(podA.namespace, podA.slug, "nothing-to-find");
  expect(hidden.mcp[OAUTH_NAME].tools).toEqual(["list_notes"]); // echo_read is hidden until re-consent
  // re-consent restores it
  await a.page.goto("/agents/connections");
  await row.getByRole("button", { name: `Review tools of ${OAUTH_NAME}`, exact: true }).click();
  await expect(a.page.getByTestId("consent-panel")).toBeVisible({ timeout: 60_000 });
  await a.page.getByTestId("consent-allow").click();
  await expect(row.getByTestId("connection-badge")).toContainText("2 tools exposed", { timeout: 60_000 });
  const after = (await connectionsOf(a.page, baseURL!, a.token)).find((c) => c.registration?.name === OAUTH_NAME)!;
  expect(after.status).toBe("connected"); expect(after.exposed_tools).toEqual(["echo_read", "list_notes"]);
  await a.page.screenshot({ path: `${SHOTS}/mcp-ac3-reconsented.png`, fullPage: true });
  ssh(`curl -s -o /dev/null -X POST ${MCP}/admin/reset -H "X-Admin-Key: ${adminKey}"`);
  await a.context.close();
});
