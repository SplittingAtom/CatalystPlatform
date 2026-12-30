/** In-product How-to guides.
 *
 * Rendered at /docs (HTML) and served raw at /docs/raw[/{slug}] as
 * text/markdown so agents working inside Foundry containers can fetch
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

Idle Runtimes auto-hibernate (volume and uncommitted work survive) — resume from the row. Rows show CPU/memory sparklines, uptime, the attached bundle, and a git sync badge (green synced / amber uncommitted / blue to-push — click it to open the Runtime and commit). Inside the opened view, the top bar adds live CPU/RAM meters and a **Logs** drawer — see [Live telemetry & logs](/docs/live-telemetry-and-logs).`,
  },
  {
    slug: "live-telemetry-and-logs",
    title: "Live telemetry & logs",
    body: `# Live telemetry & logs

While you're connected to a container (the embedded view a row's plug icon
opens), the top bar shows **live telemetry** next to the git status:

- **CPU** — rolling sparkline + current percent of the container's CPU limit.
- **MEM** — rolling sparkline + current usage (MiB/GiB) against the RAM limit.

Values update every ~7 seconds. Use them to catch a runaway cell or a
climbing-memory kernel before it dies. Streams pause while the tab is hidden
and resume on focus.

## The live log viewer

Click **Logs** in the top bar to open a drawer under your notebook (drag its
top edge to resize) — the same viewer backs the **Logs** action on Runtime
rows. Lines appear within ~2 seconds of the container writing them. Controls:

- **Follow** — auto-scrolls to new output. Scroll up to pause; click the
  "N new lines" pill to jump back to live.
- **Filter** — live text filter over the buffer.
- **Levels & color** — INFO/WARN/ERROR/DEBUG lines are highlighted; ANSI
  colors from your tools render as-is.
- **Toggles** — timestamps (from Kubernetes), line wrap, initial tail
  length (100/300/1000).
- **Previous container** — the pre-crash log tail after a restart.
- **Copy / Download / Clear** — act on the visible (filtered) buffer.

If the container stops or restarts, the stream ends with a visible divider
and reconnects to the new container automatically. Long sessions are safe:
the viewer keeps the most recent 5,000 lines and tells you when it trims.`,
  },
  {
    slug: "create-a-container",
    title: "Create a Foundry Container",
    body: `# Create a Foundry Container

Containers are the images Runtimes launch from. Admins manage them at
**Settings → Containers**. There are three ways to add one:

## Import an existing image

1. **Containers → Import image**.
2. Name it, paste the image reference (\`docker.io/…\` or any registry), set the app port.
3. Import re-tags the image into the platform registry as **v1** and stores a
   one-line Dockerfile (\`FROM <image>\`) so you can extend it later.

## Build from a Dockerfile

1. **Containers → Build from Dockerfile**.
2. Write the Dockerfile in the editor (syntax-highlighted), set the app port
   your server listens on, and click **Build**. The in-cluster builder pushes
   the image and activates **v1** when it completes.

Rules that matter for the Dockerfile:

- **No COPY/ADD** — there is no build context; write files with \`RUN printf\` or fetch them with \`curl\`.
- **Serve on the app port** via your \`CMD\`, binding \`0.0.0.0\`.
- **The persistent volume mounts over \`/home/workspace\`** — anything baked
  there is shadowed at runtime. Put config in \`/etc\` or \`/opt\`, or seed it
  from a startup script (copy-if-absent keeps user edits).
- Runtimes get model-gateway access injected as env (\`OPENAI_BASE_URL\`,
  \`OPENAI_API_KEY\`, …) — read these at start rather than baking keys in.
  The key **rotates on resume**, so never cache it to disk.
- 128 KB Dockerfile limit; one build per container at a time.

## Fork an existing Container

The fastest way to customize: open any container (builtins included) →
**Overview → Fork**, name the copy, and **Create fork**. The fork copies the
source's current Dockerfile, app port, and supported runtime types, then
builds **v1** of the copy immediately. It is fully independent from that
point — edit its Dockerfile and version it without ever touching the
original.

If the source's Dockerfile uses \`COPY\`/\`ADD\` (true of some builtins seeded
from the platform repo), the fork's first build fails on the missing build
context — open the fork's **Dockerfile tab**, inline those files with
\`RUN printf\` (the build log names the missing file), and **Save & Build**.

## Edit & version

Click a container row (or its pencil icon) to open the detail view:

- **Dockerfile tab** — edit, then **Save only** or **Save & Build new
  version** (with an optional note). Each build becomes an immutable
  version \`v1, v2, …\`; a successful build auto-activates.
- **Versions tab** — every version with status and note. **Activate** an
  older version to roll back, **Rebuild** to re-run one, **Deprecate** to
  block a version from activation and new Runtimes (existing ones keep
  running; **Restore** reverses it). The active version can't be deprecated.
- **Overview tab** — disable a container to hide it from provisioning
  pickers without deleting it.`,
  },
  {
    slug: "create-an-application",
    title: "Create an Application",
    body: `# Create an Application

Application Workloads serve an app at its own subdomain —
\`https://<subdomain>.app.foundry.atom.splittingatom.io\` — with TLS and
access control handled by the platform. Open your Project page → **New
Workload** → **Application**. The next step asks where the app comes from:

## Run from repo

Run a script straight from this Project's repo — no image to build.

1. Pick a **framework**: Streamlit, Flask, Django, Plain Python, Node.js,
   or Custom command.
2. Pick the **entry file** from the repo file browser (Django is pinned to
   \`manage.py\`; a conventional file like \`app.py\` or \`index.js\` is
   pre-selected when it exists).
3. The **app port** and **run command** fill in from the preset — edit them
   if your app differs. The command must bind \`0.0.0.0\` on the app port.
4. Set the **subdomain** and **access** tier, then **Create**.

Dependencies install automatically on first boot: \`requirements.txt\` is
pip-installed into a virtualenv on the Workload's volume (Node runs
\`npm install\` when \`package.json\` exists), and the chosen framework is
installed even if the repo forgot to list it. The first boot can take a few
minutes; later boots reuse the installed packages.

**Custom command** runs anything the runtime image can execute — pick the
Python or Node runtime, keep the \`foundry-app-run -- \` prefix to get the
dependency install, and remember the port field must match the port your
command serves on.

A \`foundry.yaml\` in the repo root (\`app: {command, port, health_path}\`)
**overrides** what you enter in the dialog — the Manage modal's Process
section shows which source is in effect.

## Container image

Deploy a Container that already serves the app (a third-party image like
n8n, or one you built — see
[Create a Foundry Container](/docs/create-a-container)). The Container must
be marked as supporting the Application type; its app port is used unless
overridden by \`foundry.yaml\`.

## Access tiers

- **Private** — only you (signed in) can open the URL.
- **Workspace** — members of the Project's workspace.
- **Authenticated** — anyone with a Foundry account.
- **Public** — no sign-in; the URL is open.

## After it's running

The tile's **Manage** action shows health (with pre-crash logs after a
crash), the running **Process** (command, port, config source), git-ref
**deploys with rollback** over the last 5 SHAs, and volume snapshots.
A deploy runs in the background: Manage shows the step it is on
(fetching, installing dependencies, checking out, restarting, starting). If
installing \`requirements.txt\` fails, the deploy fails with pip's last
lines and the version that was running keeps serving.
Notes:

- Subdomains are unique across the platform — pick a fresh one if Create
  reports a conflict.
- Applications stay up: they don't hibernate like Development Workloads.
- App state on the volume survives restarts and Container upgrades.

Every running Application also appears on the **App Launcher** —
https://apps.foundry.atom.splittingatom.io (or **Apps** in the top bar) — a
tile wall of everything you can reach. Serve a \`/favicon.ico\` (or declare
\`<link rel="icon">\`) and your tile uses it; otherwise it gets a monogram.`,
  },
  {
    slug: "deploy-a-model",
    title: "Deploy a model as an endpoint",
    body: `# Deploy a model as an endpoint

Turn a trained model into a versioned REST endpoint without building an
image or pushing to git. Project page → **Workloads** → **Models** tab →
**Deploy Model**.

## Save the model with a signature

The signature is what generates request validation, the test form, the
sample code and the API docs — an unsigned model is rejected in the wizard:

\`\`\`python
from mlflow.models import infer_signature
import mlflow.xgboost

signature = infer_signature(X_train, model.predict(X_train))
mlflow.xgboost.save_model(model, "models/my_model", signature=signature)
# tar it for upload:
#   tar czf models/my_model.tar.gz -C models/my_model .
\`\`\`

Flavors: xgboost, sklearn, lightgbm, and pyfunc (only if its
\`requirements.txt\` is already satisfied by the serving image). A bare
XGBoost \`.ubj\` / \`.json\` works too if you paste a signature in the wizard.

## Run the wizard

1. **Source** — upload a file, pick one off a **running Runtime's volume**
   (the notebook you just trained in — nothing to commit), a path in the
   project repo, or a Forgejo package.
2. **Validate** — the artifact is loaded inside the real serving image. A
   bad artifact or an unsatisfiable dependency fails here, with the reason.
3. **Configure** — name, slug, resource profile, and auth mode.
4. **Deploy** — in api-key mode a key named \`default\` is minted and shown
   **exactly once**. Copy it now.

Typical time from opening the wizard to a live endpoint: well under a minute.

## Call it

\`\`\`bash
curl -s -X POST "https://serve.foundry.atom.splittingatom.io/{workspace}/{project}/{model}/infer" \\
  -H "X-API-Key: csk_..." -H "Content-Type: application/json" \\
  -d '[{"age": 22, "fare": 7.25}]'
\`\`\`

Send **JSON records matched by column name** — the array is the batch, and
predictions come back in the same order. Add \`?proba=true\` for class
probabilities. A wrong column name returns a 400 naming it.

**From inside Foundry, skip the key entirely.** Every Runtime gets
\`CATALYST_SERVING_URL\` and \`CATALYST_SERVING_TOKEN\`:

\`\`\`python
import os, requests
resp = requests.post(
    f"{os.environ['CATALYST_SERVING_URL']}/{ws}/{project}/{model}/infer",
    headers={"X-API-Key": os.environ["CATALYST_SERVING_TOKEN"]},
    json=[{"age": 22, "fare": 7.25}],
)
\`\`\`

The model page's **Sample code** section generates all of this for your
signature, with an External / In-cluster toggle.

## The model page

Open a tile to get the **test console** (a form built from your signature —
keyless, works in both auth modes), **keys** (mint / rotate / revoke),
**versions**, deploy history, and live request-rate and latency charts.

## New versions

Register another version of the same model, then **Promote**. The new pod
starts alongside the old one and traffic flips only when it's healthy — so a
broken version never takes the endpoint down, it just aborts and leaves the
old one serving. **Rollback** returns to the previous version in one click;
every version is kept.

## Where the calls are recorded

Every request lands in \`catalyst_serving.logs.inference_log\` — payloads,
latency, version, which credential, and whether it came from outside, from
inside the cluster, or from the test console. Query it like any lake table:

\`\`\`sql
SELECT model_version, source, COUNT(*) AS calls
FROM catalyst_serving.logs.inference_log
WHERE model = 'my-model' GROUP BY 1, 2;
\`\`\`
`,
  },
  {
    slug: "build-a-model-with-automl",
    title: "Build a model with AutoML",
    body: `# Build a model with AutoML

Go from a spreadsheet to a live prediction endpoint
without writing code. Project page → **Build → AutoML** in the left rail.

## Launch the studio

Click **Launch AutoML Studio**. It provisions a normal Application Workload
in your project (first launch ≈ a minute); after that the page shows
**Open Studio**. The studio is workspace-visible — teammates can open it too.

## Get data in

- **Drop a CSV or Excel file** on the studio home page. It's profiled
  automatically, and a copy is committed to the project repo under \`/data\`.
- **To train on lake data**, export it to a CSV first and drop that in. The
  studio cannot read the lake itself.

## Train

Pick the column to predict (the studio ranks the promising ones), choose
Standard or Thorough effort, and train — it runs inside the studio's own
container. The results page shows honest held-out scores with baseline
context, what-if sliders, importance, calibration, and the raw proof rows.
The studio's **Help** link covers every card in plain English.

## Save and deploy

On the results page:

- **Save to project repo** commits a portable scoring kit to
  \`/models/<slug>/\` — model, input contract, metrics, and a standalone
  \`predict.py\` anyone can run with just \`pip install pandas xgboost\`.
  Saved models appear as tiles on the project's AutoML page.
- **Deploy as endpoint** publishes to Model Serving and mints an API key.
  Requirements: all model inputs must be **numbers** (the studio tells you
  when they aren't). For a yes/no model the endpoint returns the
  probability directly on plain \`/infer\` — no \`?proba\` needed:

\`\`\`bash
curl -s -X POST "https://serve.foundry.atom.splittingatom.io/{ws}/{project}/{model}/infer" \\
  -H "X-API-Key: csk_..." -H "Content-Type: application/json" \\
  -d '[{"glucose": 148, "bmi": 33.6, "age": 50}]'
\`\`\`

The deployed model shows up in the project's **Models** tab with the test
console, versions, promote/rollback, and metrics — see
[Deploy a model as an endpoint](/docs/deploy-a-model). Apps in the same
Workspace can call it keylessly via the injected \`CATALYST_SERVING_URL\` +
\`CATALYST_SERVING_TOKEN\`.

## Worked example

Project \`ml-lab/diabetes-automl\`: the \`pima_diabetes_features\` Feature
Store view → trained diabetes-risk model → endpoint \`…/diabetes-risk\` → a
Streamlit "Diabetes Risk Explorer" Application workload consuming it with
zero secrets in the repo (\`apps/diabetes-risk/app.py\`).

## If something 403s

Deploying a model needs write access to the project and
\`workspaces: contributor\`. Ask an admin to add you to the **automl-runtime-access** group.
One more caveat: don't add a \`foundry.yaml\` to a project running AutoML —
it overrides every Application workload's start command, including the
studio's. Full doc: \`docs/workspaces/automl.md\` in the platform repo.`,
  },
  {
    slug: "query-the-lake",
    title: "Query Catalyst data",
    body: `# Query Catalyst data from a container

Every container has user-bound credentials injected as env vars:
\`CATALYST_API_URL\`, \`CATALYST_API_KEY\`, \`CATALYST_ICEBERG_URI\`.
The **Lake access** button on an Runtime row shows snippets and a live table browser.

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
    slug: "environment-variables",
    title: "Set environment variables & secrets",
    body: `# Environment variables & secrets

Admins can define environment variables and secrets that are injected into
**every** container at spin-up — no per-user setup. They live at three levels
that inherit, so you set a value once at the broadest level that fits:

- **Platform** — applies to every container everywhere (platform admins).
- **Workspace** — applies to every project in that workspace (workspace owners).
- **Project** — applies to that project's containers only (project admins).

Open the **Variables** panel under **Settings** at the level you administer.

## Add a variable

1. In the **This level** view, use **Add variable**: enter a \`KEY\`, pick **plain** or **secret**, and a value.
2. **plain** values are shown in the panel; **secret** values are **write-only** — stored encrypted and never shown again (you'll see \`••••••\`). To change a secret, use **Replace secret**.
3. Keys must match \`^[A-Za-z_][A-Za-z0-9_]*$\`. Empty string is a real value (\`KEY=\`).

## Which value wins

Finer level beats broader on the same key: **project > workspace > platform**.
The **Effective** view (project settings) shows the resolved set with where each
value came from and what it overrode.

Platform **system** variables always win and can't be overridden — the
\`CATALYST_*\` lake credentials and the model-gateway keys
(\`OPENAI_BASE_URL\`, \`OPENAI_API_KEY\`, \`ANTHROPIC_BASE_URL\`,
\`ANTHROPIC_AUTH_TOKEN\`) are reserved; trying to create one is rejected.

## When changes take effect

There is **no hot-reload**. A Runtime keeps the values it started
with; an edit applies on that Runtime's **next spin-up or resume**. Hibernate
and resume (or reprovision) to pick up new values.

## Using them in a container

They are ordinary environment variables:

\`\`\`bash
printenv | sort
echo "$MY_VARIABLE"
\`\`\`

\`\`\`python
import os
os.environ["MY_VARIABLE"]
\`\`\`

## Built-in variables (set by default)

Every container also receives these **system-managed** variables automatically.
They always win over admin variables and cannot be created or overridden — the
\`CATALYST_*\` and \`WORKSPACE_*\` prefixes plus the four model-gateway keys are
reserved.

| Variable | When | What it is |
|---|---|---|
| \`WORKSPACE_SLUG\` | always | This Runtime's short id (its namespace / hostname stem) |
| \`WORKSPACE_ACCESS_TOKEN\` | JupyterLab, Marimo | Notebook auth token embedded in the in-app **Open** URL |
| \`CATALYST_API_URL\` | always | Base URL of the Catalyst lake / REST API |
| \`CATALYST_API_KEY\` | always | Per-Runtime, **user-bound** lake key — queries run as you (rotated on resume, revoked on delete) |
| \`CATALYST_ICEBERG_URI\` | always | Iceberg REST catalog endpoint (\`$CATALYST_API_URL/v1/catalyst\`) |
| \`CATALYST_MODELS_URL\` | model gateway on | Base URL of the Catalyst model gateway |
| \`OPENAI_BASE_URL\` | model gateway on | OpenAI-compatible endpoint (\`$CATALYST_MODELS_URL/v1\`) — point the OpenAI SDK here |
| \`OPENAI_API_KEY\` | model gateway on | Per-Runtime model-gateway key (OpenAI SDK) |
| \`ANTHROPIC_BASE_URL\` | model gateway on | Anthropic-format endpoint (the gateway) — point the Anthropic SDK here |
| \`ANTHROPIC_AUTH_TOKEN\` | model gateway on | Per-Runtime model-gateway key (Anthropic SDK) |
| \`PYTHONPATH\` | package bundle attached | Bundle install dir (\`/home/workspace/.packages\`) so imports resolve |

Because \`CATALYST_API_KEY\`, \`OPENAI_API_KEY\`, and \`ANTHROPIC_AUTH_TOKEN\` are
minted per Runtime, you get zero-setup lake queries and model access — see
**Query Catalyst data**. No provider key to paste; use the built-ins.`,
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

**From the portal (rescue path):** open **Storage** in the top nav, find the running Runtime's volume, click **Commit & push**, enter a message. Everything in the working tree is committed and pushed; you get the commit sha (or "nothing to commit").

Do this before deleting an Runtime — deletes remove the volume. Auto-hibernation does NOT delete anything.`,
  },
  {
    slug: "connect-with-vscode-ssh",
    title: "Connect with SSH / VS Code Remote-SSH",
    body: `# Connect with SSH / VS Code Remote-SSH

Every running **development** Workload exposes an SSH endpoint, so you can use
a real terminal or a full local editor against the container.

## 1. Register a public key (once)

Foundry → **Settings → SSH keys** (or the key icon on any running Workload
tile) → **Add key**, then paste your public key:

\`\`\`
cat ~/.ssh/id_ed25519.pub     # or: ssh-keygen -t ed25519 to create one
\`\`\`

Keys reach **running** Workloads within seconds and are installed into new
ones at start. Access is key-only: no passwords, no root login. Only the
Workload **owner's** keys are authorized (shared editors: use the in-browser
Terminal).

## 2. Connect

Click the **key icon** on a running Workload tile — it shows the exact
command and a paste-ready \`~/.ssh/config\` block:

\`\`\`
Host foundry-<slug>
  HostName <ssh host>
  Port <port>
  User workspace
  StrictHostKeyChecking accept-new
\`\`\`

- Terminal: \`ssh -p <port> workspace@<host>\`
- VS Code: install *Remote — SSH*, add the config block, then
  *Remote-SSH: Connect to Host…* → \`foundry-<slug>\` and open
  \`/home/workspace\` (the repo + your files, on the persistent volume).

The port stays the same across hibernate/resume. After a platform image
rebuild you may see a one-time host-key changed warning — the config block's
\`accept-new\` handles first connects; remove the old \`known_hosts\` entry if
ssh refuses.`,
  },
  {
    slug: "share-and-team",
    title: "Share containers & manage the team",
    body: `# Share containers & manage the team

**Team:** workspace **Settings** (gear on the workspace row or page) adds Catalyst users as Owner/Member. Project **Settings** manages per-repo collaborators (read/write/admin).

**Visibility:** members see every Runtime in a shared project, labeled with its owner. Only the owner gets lifecycle buttons.

**Share a running app:** the owner clicks the share icon on a ready Runtime — a tokened link is copied; anyone with it can open the served app (JupyterLab, n8n editor, etc.).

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
    slug: "invoke-an-agent",
    title: "Invoke a Foundry agent",
    body: `# Invoke a Foundry agent

A Foundry **agent** is a headless Runtime you call *through the platform* — never
directly. From any Runtime, the injected \`CATALYST_API_URL\` / \`CATALYST_API_KEY\`
authenticate you and enforce access control.

\`\`\`python
import os, requests

AGENT_ID = "<the agent Runtime's id>"

r = requests.post(
    f"{os.environ['CATALYST_API_URL']}/agents/{AGENT_ID}/invoke",
    headers={"X-API-Key": os.environ["CATALYST_API_KEY"]},
    json={"input": "Who are the top 3 career home run leaders?"},
    timeout=120,
)
res = r.json()
print(res["output"])                        # natural-language answer
print(res["sql"], res["row_count"])         # SQL the agent ran + row count
\`\`\`

The platform wakes the agent if it was hibernated, records the run (token usage +
a transcript), and returns the answer. Also: \`POST .../chat\` (a message list),
\`GET .../runs\` (history). Add \`"sql": "SELECT ..."\` to hand the agent raw SQL
instead of a question. Build agents from the \`foundry-agent\` reference image or
any image implementing the Foundry Agent Protocol (\`/invoke\`, \`/chat\`, \`/runs\`,
\`/healthz\`).`,
  },
  {
    slug: "headless-agent-runtime",
    title: "Run a headless Agent Runtime",
    body: `# Run a headless Agent Runtime

A **headless Agent Runtime** runs an opencode agent **non-interactively from a
prompt, to completion, then terminates** — no editor, no ingress. It is the unit
of work a **Reaction** spawns, but you can also spawn one directly.

Spawn a \`type: agent\` Runtime **with a prompt** — that is what makes it a
run-to-completion batch agent (an agent Runtime with *no* prompt stays a
persistent protocol server instead):

\`\`\`bash
curl -X POST "$CATALYST_FOUNDRY_API_URL/runtimes" \\
  -H "Authorization: Bearer $JWT" -H "Content-Type: application/json" \\
  -d '{
    "name": "profile-batting",
    "type": "agent",
    "runtime_id": "<the opencode-agent Container id>",
    "agent_prompt": "Describe baseball.mlb.batting via MCP and report its column count.",
    "agent_timeout_seconds": 300
  }'
\`\`\`

What happens: the platform runs opencode as a **k8s Job** (killed at
\`agent_timeout_seconds\`), wired to the Model Gateway + governed MCP tools with an
**agent-tier key** — no user key. On finish it captures the agent's final message
and terminates.

- **Result**: \`GET /runtimes/{id}/output\` → \`{ state, exit_code, output }\`
  (state is \`completed | failed | timeout\`). Also on the Runtime detail.
- **Usage**: \`GET /runtimes/{id}/usage\` → runtime-minutes + gateway tokens.
- **Headless guardrail**: with no human to confirm, the agent **refuses** shared-lake
  mutations (DROP/DELETE/overwrite/schema change) and writes only to its own
  project namespace. \`query_sql\` is read-only anyway.
- **Lifecycle events** on \`events:compute\`: \`compute.runtime.spawned | started |
  completed | failed | timeout\` (each with \`runtime_type: agent\`).

To let a Reaction spawn these automatically on an event, see **Create an
event-driven Reaction**.`,
  },
  {
    slug: "event-driven-reactions",
    title: "Create an event-driven Reaction",
    body: `# Create an event-driven Reaction

A **Reaction** is the wire between the Event Hub and Foundry agents: *when this
event happens, wake this agent with this prompt, under these guardrails.* The
event **is** the prompt — a template interpolates the event envelope into the
agent's opening instruction, so there is no glue code per Reaction.

Build one visually in the **Event Hub** console (the \`Reactions\` tab → the
wired \`event → match → agent → output\` canvas), or via the API:

\`\`\`bash
curl -X POST "$BFF/reactions" -H "Authorization: Bearer $JWT" \\
  -H "Content-Type: application/json" -d '{
    "name": "Auto-Profiler",
    "match":   { "streams": ["events:catalog"], "event_types": ["table.created"], "subject_glob": "*" },
    "dispatch":{ "prompt_template": "A new table {{subject.identifier}} was created by {{actor.name}}. Describe it via MCP and report a one-line profile. correlation {{correlation_id}}",
                 "runtime": { "container_slug": "opencode-agent", "timeout_seconds": 300 } },
    "guardrails": { "dedupe_key": "{{correlation_id}}", "max_concurrency": 3, "dead_man": true }
  }'
# then arm it:
curl -X POST "$BFF/reactions/{id}/arm" -H "Authorization: Bearer $JWT"
\`\`\`

**Template fields** (from the event envelope): \`{{event_type}}\`,
\`{{correlation_id}}\`, \`{{subject.identifier}}\` / \`.namespace\` / \`.catalog\`,
\`{{actor.name}}\` / \`.type\`, and \`{{data.<key>}}\`. Missing fields render empty.

**Guardrails** (governance is first-class):
- \`dedupe_key\` — one spawn per rendered value (default \`{{correlation_id}}\`), so an
  event storm wakes **one** agent.
- \`max_concurrency\` + \`rate_limit_per_min\` — caps.
- \`budget_tokens\` / \`budget_minutes\` + \`dead_man\` — exceed the budget and the
  Reaction **auto-disarms** (dead-man switch).

**Before arming**, use **Dry-run** (drawer in the canvas, or
\`POST /reactions/{id}/dry-run\`) to replay the Reaction over recent history and see
exactly which past events it would have matched and the prompt each renders into —
no agents are spawned.

**Cascades**: a spawned agent publishes its result to \`agents:results\` carrying the
**same correlation_id**, so a result can match the *next* Reaction. The whole chain
is one thread in \`catalyst.system.events\` — see the console's **Cascade** tab.`,
  },
  {
    slug: "for-agents",
    title: "For agents building in Foundry",
    body: `# For agents building in Foundry

You are (probably) running inside a Foundry container. Facts you can rely on:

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
