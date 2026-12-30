# Event-Driven Agents — Reactions, Agent Runtimes & the Event Hub Console

> **2026-12-30 (CAT-403):** the opencode image and its `opencode-agent` Container were removed from
> Foundry; agents run in Kaiju. A Reaction whose runtime is `opencode-agent` no longer dispatches.
> Reactions themselves are retired by CAT-401; this page is kept until then.

**Status:** Frozen since CAT-385, being retired. New agents, runs and Reactions are refused (HTTP 410) and no
Reaction fires. Conversational agents, with their sessions, definitions, skills, memory and MCP connections, were
removed by CAT-388. Use Kaiju to build and run agents. `COMPUTE_AGENTS_FROZEN=0` on the `compute` deployment lifts the freeze.
**Spec:** WS `0caa3c5e`
**Last updated:** 2026-07-22

The Event Hub already **emits** everything that happens in the lake; Foundry can
already **run** agents. This feature is the missing wire between them — a new
primitive, the **Reaction**: *when this event happens, wake this agent with this
prompt, under these guardrails.*

```
 a system event                     the Reaction dispatcher                a headless agent
┌──────────────────┐   XREADGROUP  ┌───────────────────────────┐  spawn   ┌──────────────────────┐
│ events:catalog   │──────────────▶│ match → guardrails → render│─────────▶│ opencode run-to-      │
│  table.created   │   (per-       │  (the event IS the prompt) │  (k8s    │ completion, MCP+GW,   │
│  corr = X        │    Reaction   └───────────────────────────┘   Job)    │ agent-tier key        │
└──────────────────┘    group)                                             └───────────┬──────────┘
                                                                                        │ agent.result (corr = X)
                                                                                        ▼
                                                                              agents:results ──▶ next Reaction
                                                                              (cascades; all threaded in
                                                                               catalyst.system.events)
```

Three ideas make it powerful and cheap:

1. **The event is the prompt.** The `EventEnvelope { subject, actor, data,
   correlation_id }` is already structured context; a template interpolates it
   into the agent's opening instruction — no glue code per Reaction.
2. **Dispatch reuses shipped machinery.** A consumer-group dispatcher (Valkey
   Streams, exactly-once within a group) matches events and spawns a **headless
   Agent Runtime**.
3. **The loop closes through the lake.** The agent publishes its result with the
   **same `correlation_id`**, which can match the next Reaction — cascades emerge
   for free, all queryable in `catalyst.system.events`.

---

## 1. The headless Agent Runtime (Phase 1)

A **Foundry Runtime of `type: agent`** that runs opencode **non-interactively
from an injected prompt, to completion, then terminates** — no editor, no
Traefik ingress, no connect URL, no server password. It reuses the opencode
data-capable image + baked Model-Gateway / MCP config; the only differences from
the interactive `opencode-tui`/`-web` runtimes are the **entrypoint** (headless
run) and the **lifecycle** (run-to-completion + wall-clock timeout).

### Two flavours of `type: agent`

| Spawned…                         | Execution                                   | Reached by |
|----------------------------------|---------------------------------------------|------------|
| **with** an `agent_prompt`       | **batch** — opencode runs the prompt as a k8s **Job**, then terminates | nothing calls in; it acts outward |
| **without** an `agent_prompt`    | the Workspace's shared headless pod (`catalyst-agent-pi`), which runs a published agent definition | `POST /agents/definitions/{id}/invoke`, or a Reaction that names the definition |

This page is about the **batch** flavour (the Reaction substrate). The presence
of `agent_prompt` on a `type: agent` create is the whole discriminator.

### Spawn contract

`POST /runtimes` (compute service) or `POST /workspaces` (alias) with:

| Field | Meaning |
|-------|---------|
| `type: "agent"` + `runtime_id` | an agent-capable Container (`supported_types` includes `agent`; e.g. `opencode-agent`) |
| `agent_prompt` (or `agent_prompt_file`) | the opening instruction. Its presence ⇒ batch run-to-completion |
| `agent_timeout_seconds` | wall-clock budget (default 900, clamped to `COMPUTE_AGENT_MAX_TIMEOUT_SECONDS`) — the Job is killed at expiry |
| `reaction_id`, `correlation_id` | passthrough (null for manual spawns; the Phase-2 dispatcher populates them) |
| `hibernate_on_completion` | policy: hibernate instead of terminate (default off) |

The provisioner injects, as **reserved** (`CATALYST_*`, admin-unshadowable) env:
`CATALYST_AGENT_PROMPT_FILE` (mounted ConfigMap), `CATALYST_AGENT_TIMEOUT`,
`CATALYST_REACTION_ID`, `CATALYST_CORRELATION_ID`, plus the existing opencode set
(agent-tier Model-Gateway virtual key → `OPENAI_*`/`ANTHROPIC_*`,
`CATALYST_MCP_URL`, `CATALYST_API_URL`/`_KEY`, `CATALYST_FOUNDRY_API_URL`).
The **agent-tier key** carries tighter TPM/RPM than an interactive key (Model
Gateway Decision 9) to contain a runaway loop.

### Lifecycle

`spawn → start → run to completion **or** timeout → terminate` (default) /
`hibernate` (policy, default off). Batch agents run as a **Job**
(`restartPolicy: Never`, `backoffLimit: 0`, `activeDeadlineSeconds =` the
timeout). They bypass the development-type idle-hibernate / 3-running cap but are
governed by the workspace `max_agent_runtimes` cap and the wall-clock timeout.
The reconciler captures the terminal state from the pod's `terminationMessage`
and emits the event.

### Identity & the headless guardrail

The agent acts **as its owner / the workspace service account** at credential
parity. But there is **no human to confirm** shared-lake mutation — so in
headless mode the confirm-before-mutate rule becomes **refuse**: the agent writes
only to its project's own namespace; shared-lake `DROP`/`INSERT OVERWRITE`/
`DELETE`/schema change is **not** performed. `query_sql` is read-only, which
naturally bounds this. The baked `AGENTS.md` primer states this rule.

### Output & usage

- **Output** — the agent's final message + exit code, captured to the pod
  `terminationMessage` and pod logs. Retrieve with `GET /runtimes/{id}/output`
  → `{ state, exit_code, output }` (also on the Runtime detail).
- **Usage** — token usage stays on the **gateway** path (joined from
  `events:models`/`models.request.completed` by the agent-tier key's workspace,
  never copied into the TSDB); runtime-minutes come from the lifecycle
  timestamps. `GET /runtimes/{id}/usage` and
  `GET /runtimes/usage/by-reaction/{reaction_id}`.
- **Events** — `compute.runtime.spawned|started|completed|failed|timeout` on
  `events:compute`, each carrying `runtime_type: agent` + `reaction_id` +
  `correlation_id`.

---

## 2. The Reaction primitive (Phase 2)

```jsonc
Reaction {
  "match":      { "streams": [...], "event_types": [...], "subject_glob": "...", "actor_filter": "...", "data_equals": { "reaction_id": "..." } },
  "dispatch":   { "prompt_template": "...", "runtime": { "container_slug": "...", "model": null, "timeout_seconds": 900 } },
  "guardrails": { "dedupe_key": "{{correlation_id}}", "dedupe_window_seconds": 3600,
                  "max_concurrency": 1, "rate_limit_per_min": 0,
                  "budget_tokens": null, "budget_minutes": null, "dead_man": true }
}
```

- **status**: `draft` → `armed` (dispatcher consumes its streams) → `disarmed`
  (paused by a human) / `tripped` (auto-disarmed by the dead-man switch).
- Durable in the `compute.reactions` table — an armed Reaction survives a
  dispatcher restart.

### Match

`event_types` (empty = any on the stream), `subject_glob` (fnmatch over
`subject.identifier`), `actor_filter` (an actor **type** — `user`/`agent`/
`system`/`service_account` — or an exact actor id; use `agent` to fire only on
agent-authored results, for cascades), and **`data_equals`** (a `{key: value}`
map — matches when `event.data[key] == value` for **all** pairs). Stream
membership is decided by which stream the dispatcher read from.

`data_equals` is what makes a **deterministic** cascade: because every
`agent.result` carries `data.reaction_id` (the reaction that spawned it), a
downstream stage with `data_equals: {"reaction_id": "<prev-stage-id>"}` fires on
**only** the previous stage's result — not on its peers, and not on the many
other agent results sharing the `agents:results` stream. The final stage's result
matches nobody, so the chain terminates. See the cascade recipe in
[building-event-driven-agents.md](building-event-driven-agents.md) §5.

### Prompt template (event-as-prompt)

Safe `{{path}}` interpolation over the envelope, a **fixed path grammar** (no eval,
no reach past the user layer — the headless refuse-mutation preamble is prepended
downstream in the container). Supported paths:

```
{{event_type}} {{source}} {{timestamp}} {{correlation_id}}
{{subject.identifier}} {{subject.namespace}} {{subject.catalog}} {{subject.type}}
{{actor.name}} {{actor.type}} {{actor.id}}
{{data.<key>}}
```

Missing fields render empty (and are reported for dry-run); output is size-capped
(16 KB).

### The dispatcher

Consumer-group workers join a group **per armed Reaction per matched stream**
(`reaction:{id}`), reusing the shipped CAT-59 machinery (XREADGROUP / XACK /
XAUTOCLAIM — exactly-once within a group, auto-retry). On a matching event:
evaluate guardrails → render the prompt → mint the scoped key → **spawn a headless
Agent Runtime** → **XACK**. A failed spawn leaves the entry **pending** (autoclaim
retries it). Because each Reaction has its own group, every Reaction independently
sees every event; because all compute replicas share a Reaction's group, **N
replicas spawn one agent per event, not N**. It runs as a compute-service
background daemon on every replica (also runnable standalone via `python -m
core.reactions.dispatcher`). Groups are created at `$`, so **arm the Reaction
before the trigger fires** or the event is missed.

### Guardrails (governance, first-class)

Evaluated on every matching event before a spawn:

- **dedupe** by the templated `dedupe_key` (default `{{correlation_id}}`) via a
  Valkey `SET NX EX` — an event storm sharing one key wakes **one** agent;
- **rate_limit_per_min** + **max_concurrency** (counts in-flight agents for the
  Reaction);
- a token / runtime-minute **budget** with a **dead-man switch** that
  **auto-disarms** (trips) the Reaction on runaway.

Decisions are observable: the dispatcher emits `reaction.skipped` /
`reaction.tripped` / `reaction.spawned` on `events:system`.

### The result loop (cascades)

When an agent finishes, the compute service publishes `agent.result` to
`agents:results` as an **AGENT** actor carrying the **source `correlation_id`** +
`reaction_id` + output. That result can itself match another armed Reaction →
cascades. The whole chain is one thread in `catalyst.system.events`.

> Example cascade (real, from the durable log), one `correlation_id`:
> `system table.created` → `user reaction.spawned` → `agent agent.result` →
> `user reaction.spawned` → `user reaction.skipped` (dedupe bounds the loop) →
> `agent agent.result`.

---

## 3. The Event Hub Console (Phase 3)

In the Foundry portal at **`/event-hub`** (nav: **Event Hub**), six surfaces:

| Tab | What it does |
|-----|--------------|
| **Firehose** | live SSE feed of every event, a streams rail with live counts + click-to-filter, subject-glob / event-type filters, agent-authored events tagged |
| **Reactions** | the visual builder — a wired `event → match → agent → output` graph; create/edit/arm/disarm; **reveal** the exact prompt an event renders into; an inline **dry-run** drawer |
| **Gallery** | forkable recipes — Auto-Profiler, PII Sentinel, Event-Driven Pipeline, Query Cost Watchdog, Autonomous Data Steward |
| **Cascade** | trace by `correlation_id` → the ordered hop chain from `catalyst.system.events`, user vs agent hops distinguished |
| **Fleet & Budget** | awake agent Runtimes + per-Reaction token/minute spend against budget, with dead-man state |
| *(dry-run)* | replay a draft Reaction over history — which past events it would have matched + the rendered prompt — **before** arming; spawns nothing |

---

## 4. API reference

All on the **compute service** (reach via the BFF `/bff/reactions/*`, or
`compute:8000` in-cluster; not proxied by `catalyst-api`).

| Method & path | Purpose |
|---------------|---------|
| `POST /reactions` | create (schema-validated; invalid → 422) |
| `GET /reactions` · `GET /reactions/{id}` | list / read |
| `PATCH /reactions/{id}` | update match/dispatch/guardrails |
| `POST /reactions/{id}/arm` · `/disarm` | arm / disarm |
| `DELETE /reactions/{id}` | delete |
| `POST /reactions/{id}/dry-run?per_stream=N` | replay over history; no spawns |
| `GET /reactions/{id}/usage` | per-Reaction runtime-minutes + gateway tokens |
| `POST /runtimes` (`type:agent` + `agent_prompt`) | spawn a headless agent directly |
| `GET /runtimes/{id}/output` · `/usage` | captured result / usage |
| `GET /runtimes/usage/by-reaction/{reaction_id}` | usage aggregated by Reaction |

Console/event reads via the BFF: `GET /bff/event-hub/sse?streams=events:all`
(live firehose), `GET /bff/event-hub/cascade/{correlation_id}` (hop chain).

---

## 5. Guardrails & operations

- **Runaway containment**: keep `dead_man: true` and set a `budget_tokens` /
  `budget_minutes` on any Reaction you arm. A tripped Reaction shows its reason in
  `disarmed_reason` and on the Fleet panel; re-arm after fixing it.
- **Disarm demo Reactions** you don't want firing on every event — an armed
  Reaction on `events:catalog`/`table.created` reacts to *every* new table; one on
  `agents:results` reacts to *every* agent result.
- **Env / config**: `COMPUTE_AGENT_DEFAULT_TIMEOUT_SECONDS` (900),
  `COMPUTE_AGENT_MAX_TIMEOUT_SECONDS` (86400), `COMPUTE_MAX_AGENT_RUNTIMES` (5),
  `REACTION_DISPATCH_ENABLED` (true), `REACTION_DISPATCH_INTERVAL_SECONDS` (1),
  `MODELS_KEY_AGENT_TPM`/`_RPM` (agent-tier limits).
- **Events land on `events:compute` / `events:system` / `agents:results`** (Valkey
  DB 1); the durable copy is `catalyst.system.events` (Iceberg).

## 6. Code map

| Area | Path |
|------|------|
| Reaction model | `models/reactions.py` |
| Repository / matcher / renderer / guardrails / dispatcher | `core/reactions/*.py` |
| Reaction API | `services/compute/reactions.py` |
| Headless agent provisioning / lifecycle | `core/compute/provisioner.py` (`is_batch_agent`, `create_agent_job`, `reconcile_agent_run`, `finalize_agent_run`) |
| Agent Job (k8s) | `core/compute/k8s_client.py` (`create_agent_job`, `read_agent_job_status`) |
| Usage attribution | `services/compute/agent_usage.py` |
| Result-loop / reaction events | `core/event_publishers.py` |
| opencode headless entrypoint + primer | removed with the opencode image (CAT-403) |
| BFF proxy | `services/workspaces/app/routes/reactions_hub.py` |
| Console UI | `apps/workspaces/src/app/event-hub/`, `.../components/event-hub/`, `.../lib/reactions.ts` |

See also: [event-hub.md](event-hub.md), [event-hub-agent-development.md](event-hub-agent-development.md),
[workspaces/developer-guide.md](workspaces/developer-guide.md).
