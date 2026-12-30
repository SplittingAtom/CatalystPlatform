# Getting Started with Catalyst Foundry

Foundry gives you a team space, git-backed projects, and one-click
containers that open in your browser — with your Catalyst Data Lake
credentials already wired in.

**URL:** https://foundry.atom.splittingatom.io — you sign in once on the
Data Lake (https://catalyst.atom.splittingatom.io) and Foundry reuses that
session automatically.

## The four steps

### 1. Create a Workspace

A **Workspace** is a team space (backed by a Forgejo organization). From the
landing page click **New Workspace** and pick a lowercase name. You become
its Owner; add teammates later via the workspace **Settings** (Owner or
Member roles).

### 2. Add a Project

A **Project** is a git repository inside a workspace — your notebooks, code,
and files, with full history. Expand your workspace (or open its page from
the breadcrumb) and click **New Project**. The Project page shows a README,
a file browser with per-file commit info, and the provisioning panel.

### 3. Provision a container

In the Project page's provisioning panel pick:

- **Container** — the runtime: JupyterLab, code-server (VS Code), Marimo,
  Langflow, n8n, or Claude Code. A readiness dot shows each runtime's state.
- **CPU / RAM** — 0.5–8 vCPU, 1–16 GiB (a workspace quota applies).
- **Packages** — optionally a package bundle to pip-install at start
  (create bundles on the top-level **Packages** page, including by dropping
  a `requirements.txt`).
- **Volume** — persistent disk size in GiB.

Click **Provision**. The project repo clones into the container, the bundle
installs, and lake credentials are injected — status streams on the row.

### 4. Connect and work

When the row shows **ready**, click the plug icon — the container opens **in
its own browser tab** inside the embedded view: the runtime UI with a **git
bar** across the top. The bar shows your branch, the last commit, and a live
sync badge — green **Up to date**, amber **N uncommitted** (click it to see
the changed files), or blue **N to push** — plus a commit-message box and
**Commit & push** button, so saving work back to the repo never leaves the
page. Instance rows show the same sync badge at a glance; clicking one jumps
into the embedded view.

The bar also carries **live telemetry**: rolling CPU and RAM sparklines with
current values (as a share of the container's own limits), updating every few
seconds while you work. Next to the git actions, the **Logs** button opens a
resizable drawer with a **live log viewer** — output appears within a couple
of seconds of the container writing it, with follow/auto-scroll (scroll up to
pause; a "N new lines" pill jumps back to live), text filtering, log-level
highlighting, ANSI colors, timestamp and wrap toggles, previous-container
(pre-crash) logs, and copy/download. Container restarts show up as a divider
in the stream rather than silently splicing output.

Other row actions: **Logs** (the same live viewer in a modal), **Share**
(copies a tokened link a teammate can open), **Hibernate/Resume**, **Delete**,
and **Lake access** (your injected credentials + starter snippets + a lake
table browser).

## Good to know

- **Your lake access is already configured.** Every development container gets
  `CATALYST_API_URL`, `CATALYST_API_KEY` (user-bound), and
  `CATALYST_ICEBERG_URI`. In Python runtimes, `import catalyst_lake` and go —
  see the [developer guide](developer-guide.md). An **application** reads only the
  tables it lists in `foundry.yaml`:
  [Lake access for applications](developer-guide.md#lake-access-for-applications).
- **Idle containers hibernate automatically.** An idle instance (sustained
  low CPU past the admin-configured window) is stopped with the reason
  "Auto-hibernated (idle)"; its volume and uncommitted work survive. Resume
  from the row.
- **Rescue uncommitted work** any time from the top-level **Storage** page:
  **Commit & push** commits everything in a running container back to its
  repo.
- **Teammates see your instances** in shared projects (owner-labeled); only
  the owner can act on them, and sharing the served app is an explicit action.
- The **user badge** (top right) has My Gists and your Catalyst User
  Settings; administrators also get **Workspaces Settings** — area shortcuts
  plus the idle-reclamation rules.
- Short task guides live in-product at
  https://foundry.atom.splittingatom.io/docs.

## Sample projects

The `showcase` workspace holds working examples: `getting-started` (this
tour), `pkg-demo` (package bundle + lake query), `data-eng` (ETL scaffold),
`checkpoint-flow` (commit-and-push), plus per-runtime demos in
`catalyst-demos` (JupyterLab, Marimo, and n8n against real lake tables).
