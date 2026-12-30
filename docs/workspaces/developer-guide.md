# Foundry Developer Guide — Working with Catalyst Data

How to read and process Catalyst Data Lake data from inside a Foundry
container. Applies equally to humans and to agents (Claude Code runtime or
any process running in an instance).

## Credentials are injected — never hardcode any

Every development container carries user-bound credentials as environment
variables. **Applications are different**: see
[Lake access for applications](#lake-access-for-applications).

| Variable | Meaning |
|---|---|
| `CATALYST_API_URL` | Catalyst REST API base (in-cluster URL) |
| `CATALYST_API_KEY` | Per-instance lake key, acting as **you** |
| `CATALYST_ICEBERG_URI` | Iceberg REST catalog (`.../v1/catalyst`) |

The lake key keeps working for as long as the container runs, and stops working
when it is stopped or deleted; starting it again gives it a new one. If you
revoke the key yourself (it is listed with your API keys as `workspace-lake-…`),
or your password is changed or reset, it stays revoked until you stop and start
the container.

The **Lake access** button on any instance row shows these names, starter
snippets, and a live table/column browser.

## Lake access for applications

Everyone who can open an application sees what it shows, so an application does
not get your lake access. It reads only the tables it lists in the
`foundry.yaml` at the root of its project:

```yaml
app:
  command: foundry-app-run --ensure flask -- python app.py
  port: 8080
  lake_tables:
    - baseball.mlb.batting
    - baseball.mlb.pitching
```

- **No `lake_tables`, or an empty list:** the application gets no lake key.
  `CATALYST_API_KEY` and `CATALYST_API_URL` are not set.
- **With tables:** `CATALYST_API_KEY` can only call `POST /query/sql`, only with a
  single `SELECT`, and only on those tables. Every other endpoint answers 403,
  and so does a query on any other table. The Iceberg catalog, Arrow Flight and
  the DataFusion engine are not available to applications.
- **Never more than you can read.** The key belongs to the application's owner,
  and the owner's permissions, row filters and masks are checked on every query.
  If the owner loses access to a table, so does the application.
- **Views** work when every table behind the view is listed.
- **Names** are written in full (`catalog.namespace.table`), at most 50, no
  wildcards. A malformed list stops the application from being created or started.
- **Changes** take effect when the application is stopped and started. The file is
  read from the project's `main` (or `master`) branch, so push first.

`foundry.yaml` applies to every application in the project.

### Applications created before this rule

They keep running with their owner's key until they are moved. To move one, add
`lake_tables` to its `foundry.yaml` (`lake_tables: []` if it does not read the
lake), push, then stop and start it. `GET /compute/lake-keys/owner-applications`
lists the ones that are left.

### AutoML Studio

AutoML Studio has no lake access. It gets `CATALYST_DEPLOY_KEY` instead, which can
only create, deploy and promote models in its own project and read a deployment's
status.

## Python: `catalyst_lake` (preinstalled in JupyterLab & Marimo)

```python
import catalyst_lake

# Columnar envelope: {schema, data, row_count, ...}
res = catalyst_lake.sql("""
    SELECT player_id, SUM(hr) AS hr
    FROM mlb.lahman.batting
    GROUP BY player_id ORDER BY hr DESC LIMIT 10
""")

catalyst_lake.df("SELECT ...")          # pandas DataFrame (pandas required)
catalyst_lake.tables()                  # all visible table identifiers
catalyst_lake.schema("mlb.lahman", "batting")  # real column names/types
```

Errors raise `catalyst_lake.CatalystError` carrying the API's detail.

## SQL rules that will save you time

- Tables use `catalog.namespace.table` notation: `mlb.lahman.batting`,
  `sales.raw.orders`.
- **Columns are snake_cased at ingestion and sometimes renamed** — Lahman's
  `2B` became `c_2_b`. Don't guess: use `catalyst_lake.schema(...)`, the
  Lake access browser, or `GET /query/{ns}/{table}?limit=1`.
- Reserved words need quoting (`"double"`).
- Queries are limited to about **120 s** (`/query/sql`; 110 s on the Flight
  server). A timeout returns JSON with `error_code: "TIMEOUT"`, not an empty
  body. For very large tables (e.g. `nyc.tlc_raw.yellow_trips`, 201M rows) pass `"engine": "datafusion"`
  (or `"auto"`), or call the DataFusion HTTP endpoint directly with your
  `X-API-Key`. Aggregate/filter server-side and keep result sets small. Details
  and a Python example: [Time limits and long-running queries](../query.md#time-limits-and-long-running-queries-notebooks-workspaces-n8n).

## Any language: the REST API

```bash
curl -s -X POST "$CATALYST_API_URL/query/sql" \
  -H "X-API-Key: $CATALYST_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"sql": "SELECT product, SUM(quantity*price) AS revenue
               FROM sales.raw.orders GROUP BY product"}'
```

Useful endpoints: `POST /query/sql`, `GET /tables`,
`GET /query/{ns}/{table}?limit=N` (also reveals the schema),
`GET /tables/{ns}/{table}/metadata`. Responses use the columnar envelope
(`schema` + column-oriented `data`).

## n8n automations

The n8n runtime is pre-wired for Catalyst:

- `$env` access is enabled — HTTP Request nodes can use
  `{{ $env.CATALYST_API_URL }}` / `{{ $env.CATALYST_API_KEY }}`.
- A **"Catalyst API"** Header-Auth credential (X-API-Key) is imported at
  container start.
- Every `workflows/*.json` in the project repo is auto-imported at start —
  keep workflows in git as the source of truth (an `id` field is derived
  from the filename if missing).

## Invoking a Foundry Agent

A Foundry **agent** Runtime is a headless service you call *through the
platform* — never directly. From any Runtime the injected `CATALYST_API_URL` /
`CATALYST_API_KEY` authenticate you and enforce GBAC:

```python
import os, requests

AGENT_ID = "d1719afb-b285-44a6-9f6e-eccb439f582e"   # the agent Runtime's id

r = requests.post(
    f"{os.environ['CATALYST_API_URL']}/agents/{AGENT_ID}/invoke",
    headers={"X-API-Key": os.environ["CATALYST_API_KEY"]},
    json={"input": "Who are the top 3 career home run leaders?"},
    timeout=120,
)
res = r.json()
print(res["output"])                       # natural-language answer
print(res["sql"], res["row_count"])        # the SQL the agent ran + rows
print(res["tokens_in"], res["tokens_out"]) # token usage for the run
```

The platform wakes the agent if it was hibernated, records the run (tokens + a
transcript), and returns the answer. Also available: `POST .../chat` (a message
list) and `GET .../runs` (run history). You can hand raw SQL instead of a
question by adding `"sql": "SELECT ..."` to the body. Build agents from
`docker/compute-runtimes/foundry-agent` (the reference adapter) or any image
implementing the Foundry Agent Protocol; see
[overview.md](overview.md#agents--the-invocation-choke-point).

## Event-driven agents (Reactions)

Wire a lake event to an agent with a **Reaction**: *when this event happens, wake
this agent with this prompt, under these guardrails.* The event **is** the prompt
— a template interpolates the event envelope (`{{subject.identifier}}`,
`{{actor.name}}`, `{{data.*}}`, `{{correlation_id}}`) into the agent's opening
instruction, so there's no glue code.

Build one in the **Event Hub** console (`/event-hub` → Reactions canvas), or:

```bash
curl -X POST "$BFF/reactions" -H "Authorization: Bearer $JWT" -d '{
  "name": "Auto-Profiler",
  "match":    {"streams":["events:catalog"],"event_types":["table.created"]},
  "dispatch": {"prompt_template":"A new table {{subject.identifier}} was created. Describe it via MCP and report a one-line profile.",
               "runtime":{"container_slug":"opencode-agent","timeout_seconds":300}},
  "guardrails":{"dedupe_key":"{{correlation_id}}","max_concurrency":3,"dead_man":true}
}'
curl -X POST "$BFF/reactions/{id}/arm" -H "Authorization: Bearer $JWT"
```

On a match, the dispatcher spawns a **headless Agent Runtime** (opencode,
run-to-completion) whose prompt is the rendered event; the result is published to
`agents:results` with the same `correlation_id`, so results can chain into further
Reactions (cascades, visible in the console's Cascade tab). **Guardrails** are
first-class: `dedupe_key` collapses an event storm to one spawn, `max_concurrency`
/ `rate_limit_per_min` cap volume, and a token/minute `budget` + `dead_man` switch
auto-disarms a runaway. **Dry-run** a draft over history before arming
(`POST /reactions/{id}/dry-run`) — it shows the matches and rendered prompts and
spawns nothing.

You can also spawn a headless agent directly — `POST /runtimes` with
`type:"agent"` **and** an `agent_prompt` (run-to-completion; killed at
`agent_timeout_seconds`), then read `GET /runtimes/{id}/output`. Full reference:
[event-driven-agents.md](../event-driven-agents.md).

## Package bundles

Need pandas/scikit-learn/etc.? Create a bundle on the **Packages** page
(drop a `requirements.txt` or add rows) and select it when provisioning.
Bundles install to `/home/workspace/.packages` via an init container and are
importable immediately (`PYTHONPATH` is set).

## Git flow

The project repo is cloned to `/home/workspace` with a push-capable remote
(your managed token is embedded). Three ways to get work back to the repo:

1. Normal `git add/commit/push` from inside the container.
2. The **git bar** on the embedded instance view — live synced/uncommitted/
   to-push badge (click for the changed-file list), commit message box, and
   Commit & push.
3. **Storage → Commit & push** — checkpoint a running container from the
   portal (reports the commit sha, or nothing-to-commit).

## SSH & VS Code Remote-SSH

Full guide: [ssh-access.md](ssh-access.md).

Every **running development Runtime** exposes sshd on a per-Runtime NodePort,
so you can attach a real terminal or a full local editor:

1. **Register a public key** (once): Foundry → Settings → **SSH keys**, or the
   key icon on a running Workload tile. Paste the output of
   `cat ~/.ssh/id_ed25519.pub`. Keys are written to your running development
   Runtimes within seconds and installed into new ones at start.
2. **Connect**: the tile's key icon shows the exact command and a paste-ready
   `~/.ssh/config` block (`Host foundry-<slug>`). For VS Code, install
   *Remote — SSH*, add the block, then *Connect to Host…* → `foundry-<slug>`
   and open `/home/workspace`.

Programmatic discovery: `GET /bff/runtimes/{id}/ssh` returns
`{host, port, user, ssh_command, ssh_config}` (editor access required; 409
unless the Runtime is a ready development type). Key management:
`GET/POST /bff/me/workspace-ssh-keys`, `DELETE /bff/me/workspace-ssh-keys/{id}`.

Notes:

- Auth is **pubkey-only** — no passwords, `PermitRootLogin no`. Only the
  Runtime **owner's** keys are authorized (shared editors: use the in-browser
  Terminal). Removing a key revokes access on running Runtimes within seconds.
- The port stays **stable across hibernate/resume** (the provisioner re-pins
  the NodePort; if it was taken while hibernated a new one is allocated and
  the UI/API always show the current value).
- Host keys are baked into the runtime image, so a platform image rebuild
  triggers a one-time `REMOTE HOST IDENTIFICATION HAS CHANGED` warning —
  drop the stale `known_hosts` entry and reconnect.
- These keys are separate from your Forgejo **git** SSH keys.

## Telemetry & logs while you work

The embedded view's top bar shows **live CPU/RAM sparklines** for your
container (percent of its own limits, ~7s cadence) — useful for spotting a
runaway cell or an out-of-memory trajectory before the kernel dies. The
**Logs** button opens a resizable drawer streaming the container's stdout
live: follow/auto-scroll (scroll up to pause, jump back with the
"N new lines" pill), text filter, level highlighting, ANSI colors,
timestamps, previous-container (pre-crash) logs, and copy/download. If the
container restarts, the stream marks the boundary with a divider and resumes
on the new container automatically. The same viewer backs the **Logs**
action on Runtime rows.

## For agents

Machine-readable how-to guides are served without markup:

```
GET https://foundry.atom.splittingatom.io/docs/raw          # index
GET https://foundry.atom.splittingatom.io/docs/raw/{slug}   # one guide
```

Recommended agent bootstrap inside a container: read `/docs/raw`, then
`catalyst_lake.tables()` / `.schema()` to discover data before writing SQL.
