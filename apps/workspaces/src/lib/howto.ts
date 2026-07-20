/** In-product How-to guides.
 *
 * Rendered at /docs (HTML) and served raw at /docs/raw[/{slug}] as
 * text/markdown so agents working inside Workspaces containers can fetch
 * them without scraping HTML. Keep each guide short and task-oriented;
 * deep material lives in the repo docs (docs/workspaces/). */

export interface HowTo {
  slug: string;
  title: string;
  body: string;
}

export const HOWTOS: HowTo[] = [
  {
    slug: "provision-a-container",
    title: "Provision a container",
    body: `# Provision a container

1. Open your Project page (Workspaces → workspace → project).
2. In the provisioning panel choose:
   - **Container** — JupyterLab, code-server, Marimo, Langflow, n8n, or Claude Code (the dot shows runtime readiness)
   - **CPU / RAM** — 0.5–8 vCPU, 1–16 GiB (workspace quota applies)
   - **Packages** — optional bundle to pip-install at start
   - **Volume** — persistent disk in GiB
3. Click **Provision**. The repo clones in, the bundle installs, and lake credentials are injected.
4. When the row shows **ready**, click the plug icon — the container opens **in its own tab** with a git-status bar above the app (branch, sync badge, Commit & push).

Idle instances auto-hibernate (volume and uncommitted work survive) — resume from the row. Rows show CPU/memory sparklines, uptime, the attached bundle, and a git sync badge (green synced / amber uncommitted / blue to-push — click it to open the container and commit).`,
  },
  {
    slug: "query-the-lake",
    title: "Query Catalyst data",
    body: `# Query Catalyst data from a container

Every container has user-bound credentials injected as env vars:
\`CATALYST_API_URL\`, \`CATALYST_API_KEY\`, \`CATALYST_ICEBERG_URI\`.
The **Lake access** button on an instance row shows snippets and a live table browser.

**Python (JupyterLab / Marimo — preinstalled):**

\`\`\`python
import catalyst_lake
res = catalyst_lake.sql("SELECT player_id, SUM(hr) AS hr FROM mlb.lahman.batting GROUP BY player_id ORDER BY hr DESC LIMIT 10")
catalyst_lake.tables()                       # discover tables
catalyst_lake.schema("mlb.lahman", "batting")  # real column names
\`\`\`

**Any language:**

\`\`\`bash
curl -s -X POST "$CATALYST_API_URL/query/sql" \\
  -H "X-API-Key: $CATALYST_API_KEY" -H "Content-Type: application/json" \\
  -d '{"sql": "SELECT 1"}'
\`\`\`

Rules: tables are \`catalog.namespace.table\`; columns are snake_cased and sometimes renamed at ingestion (Lahman \`2B\` → \`c_2_b\`) — check the schema instead of guessing; quote reserved words (\`"double"\`); keep scans on huge tables filtered (≈30s API timeout).`,
  },
  {
    slug: "package-bundles",
    title: "Use package bundles",
    body: `# Use package bundles

Bundles pip-install Python packages into a container at provision.

1. Open **Packages** in the top nav.
2. **New bundle** → name it, then either **drop a requirements.txt** on the dialog or add packages one at a time (optional version per package).
3. Edit an existing bundle by expanding it — add/remove rows and **Save changes**.
4. When provisioning a container, pick the bundle in the **Packages** selector.

Packages land in \`/home/workspace/.packages\` (already on \`PYTHONPATH\`) — import them immediately.`,
  },
  {
    slug: "commit-and-push",
    title: "Save work back to the repo",
    body: `# Save work back to the repo

Work inside a container lives on its volume until committed.

**From the git bar (easiest):** every open container shows a git bar on top — the sync badge tells you if you owe a commit (click the amber badge to list the changed files), type a message, hit **Commit & push**.

**From inside the container:** the repo is cloned to \`/home/workspace\` with a push-capable remote — use normal \`git add/commit/push\`.

**From the portal (rescue path):** open **Storage** in the top nav, find the running instance's volume, click **Commit & push**, enter a message. Everything in the working tree is committed and pushed; you get the commit sha (or "nothing to commit").

Do this before deleting an instance — deletes remove the volume. Auto-hibernation does NOT delete anything.`,
  },
  {
    slug: "share-and-team",
    title: "Share containers & manage the team",
    body: `# Share containers & manage the team

**Team:** workspace **Settings** (gear on the workspace row or page) adds Catalyst users as Owner/Member. Project **Settings** manages per-repo collaborators (read/write/admin).

**Visibility:** members see every instance in a shared project, labeled with its owner. Only the owner gets lifecycle buttons.

**Share a running app:** the owner clicks the share icon on a ready instance — a tokened link is copied; anyone with it can open the served app (JupyterLab, n8n editor, etc.).

**Rename/delete:** project rename & delete live on the Project page header; workspace delete (with cascade confirmation) is in workspace Settings.`,
  },
  {
    slug: "n8n-automations",
    title: "Build n8n automations on Catalyst",
    body: `# Build n8n automations on Catalyst

The n8n runtime is pre-wired for the lake:

- HTTP Request nodes can use \`{{ $env.CATALYST_API_URL }}\` and \`{{ $env.CATALYST_API_KEY }}\` directly.
- A **Catalyst API** Header-Auth credential is imported at start.
- Every \`workflows/*.json\` in the project repo is **auto-imported** when the container starts — keep workflows in git (an \`id\` is derived from the filename if missing).

Flow: provision an n8n container → open it → your repo workflows are already listed → run or extend them → export changed workflows back into \`workflows/\` and commit (Storage → Commit & push works too).`,
  },
  {
    slug: "for-agents",
    title: "For agents building in Workspaces",
    body: `# For agents building in Workspaces

You are (probably) running inside a Workspaces container. Facts you can rely on:

- The project repo is at \`/home/workspace\` with a push-capable git remote.
- Lake credentials are in env: \`CATALYST_API_URL\`, \`CATALYST_API_KEY\` (acts as the provisioning user), \`CATALYST_ICEBERG_URI\`. Never print the key.
- Python runtimes preinstall \`catalyst_lake\` (\`sql\`, \`df\`, \`tables\`, \`schema\`) — prefer it over hand-rolled HTTP.
- Discover before querying: \`catalyst_lake.tables()\` then \`.schema(ns, table)\` — column names are snake_cased and may be renamed from the source.
- Extra Python packages: ask a human to attach a package bundle at provision, or \`pip install --target /home/workspace/.packages\` (already on PYTHONPATH).
- Commit results with git; keep generated artifacts small and text-friendly.

All guides in raw markdown: \`GET /docs/raw\` (index) → \`GET /docs/raw/{slug}\`.`,
  },
];

export function findHowTo(slug: string): HowTo | undefined {
  return HOWTOS.find((h) => h.slug === slug);
}
