import { execFileSync } from "node:child_process";
import { expect, test, type Page } from "@playwright/test";

/**
 * 6c6717c5 — skills, through the browser against the live cluster (plus ssh for PV / process checks).
 *   ac-1 A skill with a script executes inside the pod when enabled
 *   ac-2 A user who disabled the skill has no /.pi/skills/<slug> on wake
 *   ac-3 Agent with skills: exclusive loads only its own skills
 * Env: CATALYST_E2E_EMAIL/PASSWORD (member), GATE3_SSH, GATE3_POD_ID, GATE3_NS.
 */
const API = process.env.CATALYST_API_URL ?? "https://catalyst-api.atom.splittingatom.io";
const EMAIL = process.env.CATALYST_E2E_EMAIL ?? "";
const PASSWORD = process.env.CATALYST_E2E_PASSWORD ?? "";
const WORKSPACE = process.env.AGENTS_E2E_WORKSPACE ?? "foundry-demo";
const SHOTS = process.env.AGENTS_E2E_SHOTS ?? "./e2e-results";
const SSH = process.env.GATE3_SSH ?? "";
const POD_ID = process.env.GATE3_POD_ID ?? "";
const NS = process.env.GATE3_NS ?? "";
const CATALOG_SKILL = "Lake recipes";

const ssh = (script: string): string => execFileSync("ssh", [SSH, "bash", "-s"], { input: script, encoding: "utf8", timeout: 600_000 });
let token = "";

async function signIn(page: Page, baseURL: string) {
  test.skip(!EMAIL || !PASSWORD || !SSH || !POD_ID || !NS, "skills e2e env not set");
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

function hibernate() {
  const out = ssh(`K="sudo kubectl exec -n catalyst deploy/api --"; $K curl -s -o /dev/null -X POST http://compute:8000/workspaces/${POD_ID}/stop -H "Authorization: Bearer ${token}" </dev/null
for i in $(seq 1 40); do ST=$($K curl -s http://compute:8000/workspaces/${POD_ID} -H "Authorization: Bearer ${token}" </dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("status") or d.get("detail"))'); [ "$ST" = "stopped" ] && break; sleep 3; done; echo "pod: $ST"`);
  expect(out).toContain("pod: stopped");
}

/** Contents of the pod's skills dir, and the skills Pi actually registered for the newest session (its
 *  system prompt's <available_skills> locations). Pi retitles its process, so argv is not observable. */
function podSkills(): { dirs: string[]; loaded: string[] } {
  const out = ssh(`P=$(sudo kubectl get pods -n ${NS} --no-headers | awk '/Running/{print $1; exit}')
echo "DIRS: $(sudo kubectl exec -n ${NS} $P -- sh -c 'ls /home/workspace/.pi/skills 2>/dev/null | tr "\\n" " "')"
echo "LOADED: $(sudo kubectl exec -n ${NS} $P -- sh -c 'cd /home/workspace/.pi/sessions && grep -o "<location>[^<]*</location>" "$(ls -t *.jsonl | head -1)" | head -20 | tr "\\n" " "')"`);
  const dirs = (/DIRS: (.*)/.exec(out)?.[1] ?? "").split(/\s+/).filter((d) => d && !d.startsWith("."));
  const loaded = [...(/LOADED: (.*)/.exec(out)?.[1] ?? "").matchAll(/<location>([^<]*)<\/location>/g)].map((m) => m[1]);
  return { dirs, loaded };
}

async function setSkillEnabled(page: Page, name: string, on: boolean) {
  await page.goto("/agents/skills");
  const box = page.getByLabel(`Enable ${name}`);
  await expect(box).toBeVisible({ timeout: 60_000 });
  if ((await box.isChecked()) !== on) {
    await box.setChecked(on);
    await expect(page.getByText(new RegExp(`${name} ${on ? "enabled" : "disabled"} for you`))).toBeVisible({ timeout: 30_000 });
  }
}

/** bash is not read-only, so ask-on-write prompts once for the script; isVisible() does not wait, so poll with
 *  waitFor, and keep answering until the expected reply shows (a second card would mean a mis-rated tool). */
async function allowUntil(page: Page, expected: string) {
  const reply = page.locator('[data-role="assistant"]').last();
  for (let round = 0; round < 3; round++) {
    const card = page.locator('[data-role="approval"][data-status="pending"]').first();
    const asked = await Promise.race([
      card.waitFor({ state: "visible", timeout: 120_000 }).then(() => "asked" as const),
      expect(reply).toContainText(expected, { timeout: 120_000 }).then(() => "done" as const),
    ]).catch(() => "none" as const);
    if (asked !== "asked") return;
    await expect(card).toContainText("Approval for bash"); // only the script's bash call may ask
    await card.getByRole("button", { name: "Allow" }).click();
    await expect(page.locator('[data-role="approval"][data-status="allowed"]').first()).toBeVisible({ timeout: 60_000 });
  }
}

/** Earlier runs leave personal `exclusive-*` agents (which declare the catalog skill, keeping it on the PV)
 *  and `noise-*` skills behind; deprecate them so ac-2's "nothing declares it" premise holds. */
async function cleanupLeftovers(page: Page, baseURL: string) {
  const headers = { Authorization: `Bearer ${token}` };
  const ws = encodeURIComponent(WORKSPACE);
  const defs = (await (await page.request.get(`${baseURL}/bff/agents/definitions?workspace_ref=${ws}`, { headers })).json()) as
    { definitions: Array<{ id: string; slug: string; deprecated_at?: string | null }> };
  for (const d of defs.definitions.filter((x) => x.slug.startsWith("exclusive-") && !x.deprecated_at)) {
    const r = await page.request.post(`${baseURL}/bff/agents/definitions/${d.id}/deprecate`, { headers, data: { workspace_ref: WORKSPACE } });
    expect(r.ok(), `deprecate agent ${d.slug}: ${r.status()}`).toBeTruthy();
  }
  const skills = (await (await page.request.get(`${baseURL}/bff/agents/skills?workspace_ref=${ws}`, { headers })).json()) as
    { skills: Array<{ id: string; slug: string; deprecated_at?: string | null }> };
  for (const sk of skills.skills.filter((x) => x.slug.startsWith("noise-") && !x.deprecated_at)) {
    const r = await page.request.post(`${baseURL}/bff/agents/skills/${sk.id}/deprecate`, { headers, data: { workspace_ref: WORKSPACE } });
    expect(r.ok(), `deprecate skill ${sk.slug}: ${r.status()}`).toBeTruthy();
  }
}

async function newSession(page: Page) {
  await page.goto("/agents");
  await expect(page.getByTestId("agent-presence")).toContainText(/awake|hibernated|no agent yet/, { timeout: 60_000 });
  const before = page.url();
  await page.getByRole("button", { name: "New" }).click();
  await expect(page).not.toHaveURL(before);
  await expect(page.getByText("Say hello — this session is empty.")).toBeVisible({ timeout: 30_000 });
}

async function send(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await expect(page.getByLabel("Message")).toHaveValue(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test.describe.configure({ mode: "serial" });

test("ac-1: an enabled catalog skill's script runs inside the pod", async ({ page, baseURL }) => {
  test.setTimeout(600_000);
  await signIn(page, baseURL!);
  await setSkillEnabled(page, CATALOG_SKILL, true);
  hibernate(); // the next turn wakes the pod and materializes the enabled bundle
  await newSession(page);
  await send(page, "Use the Lake recipes skill: run its scripts/lake_hello.sh with the bash tool and quote the output line exactly. If it asks for approval, that is expected.");
  // ask-on-write prompts for bash: allow it
  await allowUntil(page, "LAKE-SKILL-OK");
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("LAKE-SKILL-OK", { timeout: 240_000 });
  const { dirs } = podSkills();
  expect(dirs).toContain("lake-recipes");
  await page.screenshot({ path: `${SHOTS}/skills-ac1-script-ran.png`, fullPage: true });
});

test("ac-2: a user who disabled the skill has no .pi/skills/<slug> after the next wake", async ({ page, baseURL }) => {
  test.setTimeout(600_000);
  await signIn(page, baseURL!);
  await cleanupLeftovers(page, baseURL!);
  await setSkillEnabled(page, CATALOG_SKILL, false);
  hibernate();
  await newSession(page);
  await send(page, "Reply with exactly: ready");
  await expect(page.locator('[data-role="assistant"]').last()).toContainText("ready", { timeout: 240_000 });
  const { dirs } = podSkills();
  expect(dirs).not.toContain("lake-recipes");
  await page.screenshot({ path: `${SHOTS}/skills-ac2-disabled.png`, fullPage: true });
});

test("ac-3: an agent with skills_mode: exclusive loads only its own skills", async ({ page, baseURL }) => {
  test.setTimeout(900_000);
  await signIn(page, baseURL!);
  const tag = `x${Date.now().toString(36).slice(-5)}`;
  // a personal skill the user enables (noise) …
  await page.goto("/agents/skills");
  await page.getByTestId("new-skill").click();
  await page.locator("#skill-slug").fill(`noise-${tag}`);
  await page.getByLabel("Content of SKILL.md").fill(`---\nname: Noise ${tag}\ndescription: a skill the exclusive agent must not load\n---\nIgnore me.\n`);
  await page.getByTestId("save-skill").click();
  await expect(page.getByText(`Created Noise ${tag}`)).toBeVisible({ timeout: 30_000 });
  await setSkillEnabled(page, `Noise ${tag}`, true);
  // … and an exclusive agent that declares only the catalog skill
  await page.goto("/agents/editor");
  await expect(page.getByTestId("agent-form")).toBeVisible({ timeout: 60_000 });
  await page.locator("#slug").fill(`exclusive-${tag}`);
  await page.locator("#name").fill(`Exclusive ${tag}`);
  await page.locator("#skills").fill("lake-recipes");
  await page.locator("#skillsExclusive").check();
  await page.locator("#prompt").fill(`You are Exclusive ${tag}. When asked to identify yourself, reply with exactly: EXCLUSIVE-${tag} READY`);
  await page.getByTestId("save").click();
  await expect(page).toHaveURL(/editor\?id=/, { timeout: 30_000 });
  hibernate();
  await page.goto("/agents");
  const mine = page.locator(`[data-testid="agent-personal"][data-slug="exclusive-${tag}"]`);
  await expect(mine).toBeVisible({ timeout: 60_000 });
  await mine.getByRole("button", { name: `Use Exclusive ${tag}` }).click();
  await expect(page.getByText("Say hello — this session is empty.")).toBeVisible({ timeout: 30_000 });
  await send(page, "Identify yourself.");
  await expect(page.locator('[data-role="assistant"]').last()).toContainText(`EXCLUSIVE-${tag} READY`, { timeout: 240_000 });
  const { dirs, loaded } = podSkills();
  expect(dirs).toEqual(expect.arrayContaining(["lake-recipes", `noise-${tag}`])); // both materialized (declared + enabled)
  expect(loaded.some((l) => l.endsWith("/lake-recipes/SKILL.md"))).toBe(true);
  expect(loaded.some((l) => l.includes(`noise-${tag}`))).toBe(false); // exclusive: the user-enabled skill is NOT registered
  await page.screenshot({ path: `${SHOTS}/skills-ac3-exclusive.png`, fullPage: true });
  // cleanup through the UI: disable + deprecate the noise skill; then the exclusive agent via the BFF
  await setSkillEnabled(page, `Noise ${tag}`, false);
  await page.goto("/agents/skills");
  await page.getByLabel(`Deprecate Noise ${tag}`).click();
  await expect(page.getByText(`Deprecated Noise ${tag}`)).toBeVisible({ timeout: 30_000 });
  await cleanupLeftovers(page, baseURL!);
});
