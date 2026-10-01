import { execFileSync } from "node:child_process";
import { expect, test, type Page } from "@playwright/test";

/**
 * acdd983d — memory files (D11), through the browser against the live cluster (+ ssh for PV checks).
 *   ac-1 Agent remember call prompts (ask-on-write) and persists on allow
 *   ac-2 User edit in UI is visible to the agent on the next wake
 *   ac-3 Index cap enforced with a clear error
 * Env: CATALYST_E2E_EMAIL/PASSWORD (member), GATE3_SSH.
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const EMAIL = process.env.CATALYST_E2E_EMAIL ?? "";
const PASSWORD = process.env.CATALYST_E2E_PASSWORD ?? "";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";
const SSH = process.env.GATE3_SSH ?? "";

const ssh = (script: string): string => execFileSync("ssh", [SSH, "bash", "-s"], { input: script, encoding: "utf8", timeout: 600_000 });
let token = "";

async function signIn(page: Page, baseURL: string) {
  test.skip(!EMAIL || !PASSWORD || !SSH, "memory e2e env not set");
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

async function bff<T>(page: Page, baseURL: string, path: string, init?: { method?: string; data?: unknown }): Promise<{ status: number; body: T }> {
  const r = await page.request.fetch(`${baseURL}/bff${path}`, { method: init?.method ?? "GET", headers: { Authorization: `Bearer ${token}` }, data: init?.data });
  return { status: r.status(), body: (await r.json()) as T };
}

async function pod(page: Page, baseURL: string) {
  const r = await bff<{ runtime: { id: string; slug: string; namespace: string } | null }>(page, baseURL, `/agents/lookup?workspace_ref=${WORKSPACE}`);
  if (r.body.runtime) return r.body.runtime;
  return (await bff<{ runtime: { id: string; slug: string; namespace: string } }>(page, baseURL, "/agents/ensure", { method: "POST", data: { workspace_ref: WORKSPACE } })).body.runtime;
}

function hibernate(podId: string) {
  const out = ssh(`K="sudo kubectl exec -n catalyst deploy/api --"; $K curl -s -o /dev/null -X POST http://compute:8000/workspaces/${podId}/stop -H "Authorization: Bearer ${token}" </dev/null
for i in $(seq 1 40); do ST=$($K curl -s http://compute:8000/workspaces/${podId} -H "Authorization: Bearer ${token}" </dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("status") or d.get("detail"))'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "pod: $ST"`);
  expect(out).toContain("pod: stopped");
}

function podMemory(ns: string): { files: string[]; index: string } {
  const out = ssh(`P=$(sudo kubectl get pods -n ${ns} --no-headers | awk '/Running/{print $1; exit}')
echo "FILES: $(sudo kubectl exec -n ${ns} $P -- sh -c 'cd /home/workspace/.pi/memory 2>/dev/null && find . -name "*.md" | sort | tr "\\\\n" " "')"
echo "INDEX_B64: $(sudo kubectl exec -n ${ns} $P -- sh -c 'cat /home/workspace/.pi/memory/MEMORY.md 2>/dev/null | base64 -w0')"`);
  const files = (/FILES: (.*)/.exec(out)?.[1] ?? "").split(/\s+/).filter(Boolean);
  const b64 = (/INDEX_B64: (.*)/.exec(out)?.[1] ?? "").trim();
  return { files, index: b64 ? Buffer.from(b64, "base64").toString("utf8") : "" };
}

async function newSession(page: Page) {
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/awake|hibernated|no agent yet/, { timeout: 60_000 });
  await page.getByRole("button", { name: "New", exact: true }).click();
  await expect(page.getByText("Say hello — this session is empty.")).toBeVisible({ timeout: 30_000 });
}

async function send(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
}

const tag = `m${Date.now().toString(36).slice(-5)}`;
test.describe.configure({ mode: "serial" });

test("ac-1: remember prompts under ask-on-write and persists on allow", async ({ page, baseURL }) => {
  test.setTimeout(600_000);
  await signIn(page, baseURL!);
  // start from a known index (keeps the run idempotent)
  const put = await bff(page, baseURL!, `/agents/memory/MEMORY.md?workspace_ref=${WORKSPACE}`, { method: "PUT", data: { content: "# Memory\n\n" } });
  expect(put.status).toBe(200);
  const p = await pod(page, baseURL!);
  hibernate(p.id);
  await newSession(page);
  await send(page, `Use the remember tool now: type "project", title "Memory probe ${tag}", body "PROBE-${tag} is the probe marker." Then say done.`);
  const card = page.locator('[data-role="approval"][data-status="pending"]').first();
  await expect(card).toBeVisible({ timeout: 240_000 });
  await expect(card).toContainText("remember");
  await page.screenshot({ path: `${SHOTS}/memory-ac1-prompt.png`, fullPage: true });
  await card.getByRole("button", { name: "Allow", exact: true }).click();
  await expect(page.locator('[data-role="approval"][data-status="allowed"]').first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(new RegExp(`Remembered 'Memory probe ${tag}'`))).toBeVisible({ timeout: 120_000 });
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(/done/i, { timeout: 240_000 });
  await page.screenshot({ path: `${SHOTS}/memory-ac1-remembered.png`, fullPage: true });
  // the record
  const listed = await bff<{ files: Array<{ path: string; updated_by: string; content: string | null }> }>(page, baseURL!, `/agents/memory?workspace_ref=${WORKSPACE}`);
  const topic = listed.body.files.find((f) => f.path === `topics/project-memory-probe-${tag}.md`);
  expect(topic?.updated_by).toBe("agent"); expect(topic?.content).toContain(`PROBE-${tag}`);
  const index = listed.body.files.find((f) => f.path === "MEMORY.md");
  expect(index?.content).toContain(`[Memory probe ${tag}](topics/project-memory-probe-${tag}.md)`);
  // and the PV copy, pushed right after the note
  const pv = podMemory(p.namespace);
  expect(pv.files).toContain(`./topics/project-memory-probe-${tag}.md`); expect(pv.index).toContain(`Memory probe ${tag}`);
});

test("ac-2: a UI edit of MEMORY.md is visible to the agent on the next wake", async ({ page, baseURL }) => {
  test.setTimeout(600_000);
  await signIn(page, baseURL!);
  await page.goto("/agents/memory");
  const editor = page.getByLabel("Content of MEMORY.md");
  await expect(editor).toHaveAttribute("data-loaded", "true", { timeout: 60_000 });  // listing (with versions) loaded
  const current = await editor.inputValue();
  await editor.fill(current.replace(/\n*$/, "\n") + `- Secret phrase for the probe: PHRASE-${tag}\n`);
  await page.getByTestId("save-memory").click();
  await expect(page.getByText(/Saved MEMORY\.md v\d+/)).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${SHOTS}/memory-ac2-edited.png`, fullPage: true });
  const p = await pod(page, baseURL!);
  hibernate(p.id);
  await newSession(page);
  await send(page, "What is the secret phrase for the probe in your memory? Reply with the phrase exactly and nothing else.");
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(`PHRASE-${tag}`, { timeout: 300_000 });
  await page.screenshot({ path: `${SHOTS}/memory-ac2-recalled.png`, fullPage: true });
  expect(podMemory(p.namespace).index).toContain(`PHRASE-${tag}`);
});

test("ac-3: the 200-line index cap is enforced with a clear error (UI and API)", async ({ page, baseURL }) => {
  test.setTimeout(300_000);
  await signIn(page, baseURL!);
  await page.goto("/agents/memory");
  const editor = page.getByLabel("Content of MEMORY.md");
  await expect(editor).toHaveAttribute("data-loaded", "true", { timeout: 60_000 });
  const tooLong = Array.from({ length: 201 }, (_, i) => `- line ${i}`).join("\n") + "\n";
  await editor.fill(tooLong);
  await expect(page.getByTestId("index-lines")).toHaveText("201 / 200 lines");
  await expect(page.getByTestId("index-cap")).toContainText("capped at 200");
  await page.getByTestId("save-memory").click();
  await expect(page.getByTestId("memory-error")).toContainText(/201 lines.*capped at 200/, { timeout: 30_000 });
  await page.screenshot({ path: `${SHOTS}/memory-ac3-cap.png`, fullPage: true });
  const api = await bff<{ detail: string }>(page, baseURL!, `/agents/memory/MEMORY.md?workspace_ref=${WORKSPACE}`, { method: "PUT", data: { content: tooLong } });
  expect(api.status).toBe(422); expect(api.body.detail).toMatch(/201 lines.*capped at 200 lines/);
  const ok = Array.from({ length: 200 }, (_, i) => `- line ${i}`).join("\n") + "\n";
  expect((await bff(page, baseURL!, `/agents/memory/MEMORY.md?workspace_ref=${WORKSPACE}`, { method: "PUT", data: { content: ok } })).status).toBe(200);
  // a stale editor (wrong expected_version) is refused rather than overwriting
  const stale = await bff<{ detail: string }>(page, baseURL!, `/agents/memory/MEMORY.md?workspace_ref=${WORKSPACE}`, { method: "PUT", data: { content: "# stale\n", expected_version: 1 } });
  expect(stale.status).toBe(409); expect(stale.body.detail).toMatch(/changed since it was read/);
});
