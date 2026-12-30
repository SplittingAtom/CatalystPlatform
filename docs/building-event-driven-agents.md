# Building Event-Driven Agents — A Developer's Guide

> **2026-12-30 (CAT-403):** the opencode image and its `opencode-agent` Container were removed from
> Foundry; agents run in Kaiju. A Reaction whose runtime is `opencode-agent` no longer dispatches.
> Reactions themselves are retired by CAT-401; this page is kept until then.

**Audience:** developers building agents and applications on Catalyst's event
platform. This is the **hands-on cookbook** — it takes you from zero to a working
Reaction, then to an agent that *acts*, then to a multi-hop cascade. Every recipe
is a **real, deployed, verified example** you can copy from `deploy/demos/`.

> **Note (2026-10-31):** the live demos were decommissioned (their per-batch
> tables had grown the catalog to 2,300+ tables). `deploy/demos/` is kept as
> reference material; see `deploy/demos/README.md` before redeploying one.

For the underlying concepts and full API, read these first (or alongside):

| Doc | Read it for |
|-----|-------------|
| [event-hub.md](event-hub.md) | the Event Hub itself — streams, the envelope, publishing, feature flag |
| [event-driven-agents.md](event-driven-agents.md) | the Reaction / Agent-Runtime / Console **reference** (spec, lifecycle, full API table) |
| [event-hub-agent-development.md](event-hub-agent-development.md) | building **self-hosted** agents that poll/subscribe the Hub yourself (SSE, consumer groups, webhooks) |
| **this doc** | the **build recipes** — glue it all together into something that runs |

> **Two ways to build.** You can either (a) run your **own** long-lived process
> that consumes the Hub (consumer groups / SSE — see the agent-development guide),
> or (b) declare a **Reaction** and let the platform wake a headless agent for you.
> This guide is about (b): *when this event happens, wake this agent with this
> prompt, under these guardrails* — no glue code, no process to babysit.

---

## 1. The model in 60 seconds

```
 an event on a stream          the Reaction dispatcher            a headless agent (k8s Job)
┌────────────────────┐  match  ┌──────────────────────────┐ spawn ┌────────────────────────┐
│ events:ingestion   │────────▶│ match → guardrails →      │──────▶│ opencode, run-to-       │
│  ingestion.completed│        │ render (event IS prompt)  │       │ completion, MCP + creds │
│  correlation = X    │        └──────────────────────────┘       └───────────┬────────────┘
└────────────────────┘                                                        │ agent.result (correlation = X)
                                                                              ▼
                                                                    agents:results ─▶ can match the NEXT
                                                                    Reaction → a cascade, one thread in
                                                                    catalyst.system.events
```

Three facts that make it cheap and powerful:

1. **The event is the prompt.** The `EventEnvelope` (`subject`, `actor`, `data`,
   `correlation_id`) is already structured context. A template interpolates it
   into the agent's opening instruction — you write **no per-event glue code**.
2. **Dispatch is exactly-once per Reaction.** Each armed Reaction gets its own
   Valkey consumer group, so N compute replicas spawn **one** agent per event.
3. **The loop closes through the lake.** The agent's result is published with the
   **same `correlation_id`**, so it can match the next Reaction. Cascades emerge
   for free and are fully reconstructable from `catalyst.system.events`.

---

## 2. Anatomy of a Reaction

A Reaction is one JSON document with three parts:

```jsonc
{
  "name": "My-Reaction",
  "match": {                       // WHICH events wake it
    "streams": ["events:ingestion"],       // Valkey streams to consume (>=1)
    "event_types": ["ingestion.completed"],// [] = any type on the stream
    "subject_glob": "demo.orders_raw.*",   // fnmatch over subject.identifier
    "actor_filter": null,                  // "agent"|"user"|"system"|... or an exact actor id
    "data_equals": {}                      // match when event.data[k]==v for ALL pairs (see §5)
  },
  "dispatch": {                    // WHAT to run
    "prompt_template": "... {{subject.identifier}} ... correlation {{correlation_id}} ...",
    "runtime": { "container_slug": "opencode-agent", "model": null, "timeout_seconds": 600 }
  },
  "guardrails": {                  // HOW to contain it
    "dedupe_key": "{{subject.identifier}}", "dedupe_window_seconds": 86400,
    "max_concurrency": 2, "rate_limit_per_min": 6,
    "budget_tokens": 3000000, "budget_minutes": 180, "dead_man": true
  }
}
```

**Lifecycle:** `draft` → **`armed`** (dispatcher consumes its streams) →
`disarmed` (you paused it) / `tripped` (dead-man auto-disarmed it on budget).
Reactions are durable — an armed one survives a dispatcher restart.

**API** (compute service; reach it via the BFF `/bff/reactions/*` from outside the
cluster, or `compute:8000` in-cluster — **not** proxied by `catalyst-api`):

```bash
BFF=https://foundry.atom.splittingatom.io/bff
JWT=<admin bearer>            # POST catalyst-api /auth/login

curl -s -X POST  "$BFF/reactions"        -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' -d @reaction.json
curl -s          "$BFF/reactions"        -H "Authorization: Bearer $JWT"    # list
curl -s -X POST  "$BFF/reactions/$ID/arm" -H "Authorization: Bearer $JWT"   # arm
curl -s -X POST  "$BFF/reactions/$ID/dry-run?per_stream=200" -H "Authorization: Bearer $JWT"  # replay over history, spawns nothing
curl -s -X PATCH "$BFF/reactions/$ID"    -H "Authorization: Bearer $JWT" -H 'Content-Type: application/json' -d '{"dispatch":{...}}'
```

> **⚠ Arm before the trigger fires.** Consumer groups start at `$` (now), so an
> event published *before* the Reaction is armed is never seen. In a chain, **arm
> downstream stages first** (see §5).

---

## 3. Recipe 1 — Your first Reaction (Auto-Profiler)

**Goal:** every time a batch is ingested, wake an agent that profiles it (row
count, column ranges) — read-only. Full working copy: **`deploy/demos/demo1/`**.

### 3a. A generator that produces the trigger event

Single-file ingestion emits `ingestion.completed` on `events:ingestion`. A
CronJob is the simplest generator:

```yaml
# create a table, ingest a seeded file → fires ingestion.completed
args: ["/bin/sh","-c","
  TS=$(date +%s)
  curl -s -X POST \"$API_URL/tables\" -H \"X-API-Key: $API_KEY\" -H 'Content-Type: application/json' \
    -d \"{\\\"catalog\\\":{\\\"name\\\":\\\"demo\\\"},\\\"namespace\\\":{\\\"name\\\":\\\"sensors_raw\\\",\\\"quality\\\":\\\"bronze\\\"},\\\"table\\\":{\\\"name\\\":\\\"batch_${TS}\\\",\\\"fields\\\":[...]}}\"
  curl -sf -X POST \"$API_URL/ingest/demo.sensors_raw/batch_${TS}/json\" -H \"X-API-Key: $API_KEY\" -F \"file=@/seed/data.ndjson;type=application/json\"
"]
```

### 3b. The Reaction

```json
{
  "name": "Auto-Profiler-D1",
  "match": { "streams": ["events:ingestion"], "event_types": ["ingestion.completed"],
             "subject_glob": "demo.sensors_raw.*" },
  "dispatch": {
    "prompt_template": "A batch was just ingested: {{subject.identifier}} (correlation {{correlation_id}}). Use the catalyst MCP describe_table + query_sql_readonly to profile it (row count, each column's min/max/distinct). Report a one-paragraph profile. This is READ-ONLY — do not modify any table.",
    "runtime": { "container_slug": "opencode-agent", "timeout_seconds": 600 }
  },
  "guardrails": { "dedupe_key": "{{subject.identifier}}", "dedupe_window_seconds": 86400,
                  "max_concurrency": 2, "rate_limit_per_min": 6,
                  "budget_tokens": 3000000, "budget_minutes": 180, "dead_man": true }
}
```

### 3c. Deploy, trigger, verify

```bash
ID=$(curl -s -X POST "$BFF/reactions" -H "Authorization: Bearer $JWT" \
      -H 'Content-Type: application/json' -d @reaction.json | jq -r .id)
curl -s -X POST "$BFF/reactions/$ID/arm" -H "Authorization: Bearer $JWT"   # ARM before triggering
sudo kubectl create job -n catalyst --from=cronjob/demo1-sensors-generator kick-$(date +%s)

# watch it fire (spawn_count increments 1:1 per new batch)
curl -s "$BFF/reactions/$ID" -H "Authorization: Bearer $JWT" | jq '{name,status,spawn_count,last_triggered_at}'
```

**What "correct" looks like:** N batches → **N agents, 1:1** (dedupe by subject
holds); each agent runs only `describe_table` + `query_sql_readonly`; the
reaction stays `armed` (dead-man untripped). That's the whole loop.

---

## 4. Recipe 2 — An agent that *acts* (PII Sentinel)

**Goal:** when a column is added to a PII-staging table, an agent decides whether
it's PII and **writes a masking record**. Full copy: **`deploy/demos/demo2/`**.

Two things change from Recipe 1: the trigger is `column.added` on `events:schema`,
and the agent **writes**. Writing from a headless agent has three rules you must
respect — miss any one and the agent silently fails:

1. **Write only to your OWN namespace.** There is no human to confirm a shared-lake
   mutation, so headless agents **refuse** `DROP`/`DELETE`/`INSERT OVERWRITE`/
   `ALTER` on shared tables (the baked `AGENTS.md` primer enforces golden-rule 1).
   Record governance output to a namespace you own (e.g. `demo.pii_sentinel.*`),
   never back into the source table. Reads go through `query_sql_readonly`, which refuses anything but a single SELECT.

2. **Temp files go under `/home/workspace`, never `/tmp`.** opencode blocks writes
   to external directories; `/tmp/foo.json` is auto-rejected. Always
   `cd /home/workspace` first and write `row.json` there.

3. **The agent already has credentials — use them via `curl` + env.** The
   provisioner injects (as reserved, un-shadowable env):

   | Env var | Use |
   |---------|-----|
   | `CATALYST_API_URL` / `CATALYST_API_KEY` | lake REST (query, catalog, **ingest**); send the key as `X-API-Key` |
   | `CATALYST_MCP_URL` | wired as the `catalyst` MCP server (query_sql_readonly, query_sql, describe_table, …) |
   | `CATALYST_FOUNDRY_API_URL` | read-only self-context (the compute API) |
   | `CATALYST_CORRELATION_ID` / `CATALYST_REACTION_ID` | this run's identity |

The acting part of the prompt (record the decision to the agent's own namespace):

```text
... cd /home/workspace first; write ONE json line to /home/workspace/row.json
with fields {column_name, is_pii, mask_function, correlation_id}; then
  curl -s -X POST "$CATALYST_API_URL/ingest/demo.pii_sentinel/masking_applied/json" \
    -H "X-API-Key: $CATALYST_API_KEY" -F "file=@/home/workspace/row.json;type=application/json"
Do NOT modify demo.pii_raw (a shared source table).
```

> **Ingest gotcha (WS 9034af05).** `POST /ingest/.../json` **infers** column types
> from the file's values and appends with no coercion to the table schema. An
> ISO-8601 string (e.g. a `recorded_ts`) infers as `timestamp`; if that column was
> declared `string`, the append 500s with `Mismatch in fields`. Until the coercion
> fix lands, **declare timestamp-valued columns as `timestamp`** (or keep values
> non-ISO). Confirm your row.json field names + types match the table exactly.

---

## 5. Recipe 3 — A multi-hop cascade (`data_equals`)

**Goal:** one event ignites **three agents that wake each other, under one
`correlation_id`, and the chain terminates itself.** Full copy:
**`deploy/demos/demo3/`**.

The key is a match field, **`data_equals`**: a stage matches ONLY the *previous*
stage's `agent.result`. Every `agent.result` carries `data.reaction_id` (the
reaction that spawned it) and the source `correlation_id`, so:

```
ingestion.completed(orders)
  └─ R1 Stage-A  (match: ingestion.completed, subject_glob demo.orders_raw.batch_*)
       └─ agent A → agent.result { data.reaction_id = R1, correlation = X }
            └─ R2 Stage-B  (match: agents:results/agent.result, data_equals {reaction_id: R1})
                 └─ agent B → agent.result { data.reaction_id = R2, correlation = X }
                      └─ R3 Stage-C  (match: agent.result, data_equals {reaction_id: R2})
                           └─ agent C → agent.result { data.reaction_id = R3 }
                                └─ matches NOBODY → chain ends. No loop.
```

Why this shape is correct:

- **Deterministic, not fan-out.** Each stage keys on the exact upstream reaction
  id, so R2 fires *only* on R1's result — never on R1's peers.
- **Immune to other traffic.** `agents:results` is shared (every agent in the
  cluster posts results there). `data_equals` filters all of them out except your
  upstream stage — no cross-app bleed.
- **Single correlation.** `X` is minted by the first event and carried by every
  platform emission down the chain; it is invariant end-to-end.
- **Terminates.** The id graph is acyclic (R1→R2→R3→∅); the last result matches
  nothing. Belt-and-braces: give R2/R3 `dedupe_key: "{{correlation_id}}"` so each
  fires at most once per cascade.

**Completion-driven handoff.** Because R2 fires on R1's *result*, agent B runs
*after* A and can **read A's work product** — have each stage write a row to a
shared audit table it owns, and the next stage `SELECT … WHERE correlation_id =
'{{correlation_id}}'`. That's a real handoff, not just an event ping.

### Wiring it (id-threading + arm order)

The downstream ids don't exist until you create the reactions, so `apply.sh`
creates R1→R2→R3 and injects each id into the next stage's `data_equals`:

```bash
R1=$(curl -s -X POST "$BFF/reactions" ... -d @reaction-r1.json | jq -r .id)
R2=$(sed "s/__UPSTREAM__/$R1/" reaction-r2.json | curl -s -X POST "$BFF/reactions" ... -d @- | jq -r .id)
R3=$(sed "s/__UPSTREAM__/$R2/" reaction-r3.json | curl -s -X POST "$BFF/reactions" ... -d @- | jq -r .id)
for R in "$R3" "$R2" "$R1"; do curl -s -X POST "$BFF/reactions/$R/arm" ...; done   # ARM DOWNSTREAM FIRST
```

> **Arm R3, then R2, then R1.** If R1 fired before R2/R3 were armed, the first
> cascade's `reaction.spawned`/`agent.result` events would be missed (groups start
> at `$`). `reaction-r2.json`/`reaction-r3.json` carry `"reaction_id":
> "__UPSTREAM__"` as the placeholder the `sed` replaces — an empty/wrong id would
> make the stage match *every* agent result (a fan-out across the whole platform),
> so assert the id is non-empty before proceeding.

---

## 6. Writing prompts the agent can actually run

- **Interpolate the event.** Safe `{{path}}` grammar (no eval), fixed paths:
  `{{event_type}} {{source}} {{timestamp}} {{correlation_id}}`,
  `{{subject.identifier|namespace|catalog|type}}`,
  `{{actor.name|type|id}}`, and `{{data.<key>}}`. Missing paths render empty.
- **Name the tools.** The `catalyst` MCP server exposes `query_sql_readonly`
  (SELECT only), `query_sql`, `describe_table`, `list_tables`, `list_namespaces`, `query_event_log`,
  `poll_events`, `publish_message`, `read_group`, `ack_group`. Tell the agent
  which to use ("use the catalyst MCP `query_sql_readonly` to run …").
- **Be explicit about the write.** Spell out the `curl` (endpoint, `X-API-Key:
  $CATALYST_API_KEY`, `-F file=@/home/workspace/row.json`) and the exact field
  names. Vague prompts → the agent queries but never writes.
- **State the boundary.** End with "do not modify `<shared source>`" — it aligns
  with the refuse-mutation primer and keeps read-only agents read-only.
- **Keep it to a couple of tool calls.** Open models are slow; one query + one
  write is reliable, a five-step plan is not (see timeouts below).

---

## 7. Guardrails you must set

Set these on **every** Reaction you arm — they are your blast radius:

| Guardrail | Why |
|-----------|-----|
| `dedupe_key` + `dedupe_window_seconds` | one spawn per rendered key in the window. **This is what bounds a loop** — an event storm sharing a key wakes ONE agent. Use `{{subject.identifier}}` for per-item, `{{correlation_id}}` for per-cascade. |
| `max_concurrency` | cap simultaneously-running agents for the Reaction (0 = unlimited). |
| `rate_limit_per_min` | cap spawns/min. |
| `budget_tokens` / `budget_minutes` + `dead_man: true` | cumulative budget; exceeding it **trips** (auto-disarms) the Reaction. Always keep `dead_man` on — it's the runaway kill-switch. A tripped Reaction shows `disarmed_reason`; re-arm after fixing. |
| `runtime.timeout_seconds` | per-agent wall-clock (Job `activeDeadlineSeconds`). **600+ for open models** — 300 is too tight once an agent reads-then-writes; the run is killed at expiry regardless of progress. |

Every decision is observable: the dispatcher emits `reaction.spawned` /
`reaction.skipped` / `reaction.tripped` on `events:system`.

---

## 8. Verify & debug

**Reconstruct a cascade** — the one query that proves it worked. Find a
correlation, then dump its ordered thread from the durable log:

```sql
SELECT event_type, subject_identifier, actor_type
FROM catalyst.system.events
WHERE correlation_id = '<X>'
ORDER BY ts;
```

A healthy 3-hop cascade is exactly: `ingestion.completed` → `reaction.spawned`
(R1) → `agent.result` → `reaction.spawned` (R2) → `agent.result` →
`reaction.spawned` (R3). **Three `reaction.spawned`, one correlation, each
reaction once = 3 hops, no loop.** (Console shortcut: the **Cascade** tab traces
this by `correlation_id`; `GET /bff/event-hub/cascade/{correlation_id}`.)

Other levers:

- **Before arming:** `POST /reactions/{id}/dry-run?per_stream=N` replays over
  history — which past events it *would* match + the rendered prompt. Spawns
  nothing. Use it to catch a too-broad `subject_glob`.
- **What did the agent do?** `GET /runtimes/{id}/output` → `{state, exit_code,
  output}`. `state` is `completed` | `timeout` | `failed`. Note the cascade
  advances even on `timeout` — propagation is decoupled from agent success.
- **Spend:** `GET /reactions/{id}/usage` and
  `GET /runtimes/usage/by-reaction/{id}`.

---

## 9. Gotchas & troubleshooting

| Symptom | Cause → fix |
|---------|-------------|
| Reaction never fires | Armed *after* the event? Groups start at `$` — arm first, re-trigger. Wrong `subject_glob`/`event_types`/stream? Dry-run to check. |
| Fires on **everything** | `data_equals` id empty/wrong (matches all `agent.result`), or `subject_glob` too broad. Assert the injected id is non-empty. |
| Agent spawns but does nothing | Read-only prompt when you meant it to act, OR the write silently failed — check `/runtimes/{id}/output`. |
| "user rejected permission" / tool auto-denied | opencode headless permission gate — the `opencode-agent` image needs `opencode.json permission:{edit,bash,webfetch:allow}` (already baked; if you build a custom runtime, set it). Config is **strict JSON** — no comment keys. |
| `external_directory (/tmp/*); auto-rejecting` | Agent wrote outside the project dir. Prompt it to `cd /home/workspace` and write there. |
| Ingest returns **500 `Mismatch in fields`** | Per-file type inference disagrees with the column (ISO string → `timestamp` vs `string`). Declare the column `timestamp`, or make values non-ISO. Ticket WS 9034af05. |
| Agent `429`s on the gateway | Agent-tier keys carry tighter TPM/RPM to contain runaways. Handle it (back off / smaller prompts) — don't try to defeat it. |
| Shared-lake write refused | By design — headless agents write only their own namespace. Point the write at a namespace you own. |
| Agent `timeout` before finishing | `timeout_seconds` too low for the model + steps. Raise to 600+; shorten the prompt to fewer tool calls. |
| Cascade loops / re-fires | Dedupe missing. Give each stage `dedupe_key: "{{correlation_id}}"` and ensure the terminal stage's result matches no reaction. |

---

## 10. Reference

**Working examples in this repo** (copy these):

| Demo | Pattern | Path |
|------|---------|------|
| Auto-Profiler | single read-only agent on `ingestion.completed` | `deploy/demos/demo1/` |
| PII Sentinel | acting agent, own-namespace write, on `column.added` | `deploy/demos/demo2/` |
| Event-Driven Cascade | 3-hop `data_equals` chain, one correlation | `deploy/demos/demo3/` |

Each has `reaction*.json`, a generator `cronjob.yaml`, an `apply.sh` (idempotent
create-arm-deploy), and a README. The soak validation of all three:
`docs/demos/soak-report.md`.

**Further reading:** [event-driven-agents.md](event-driven-agents.md) (reference &
code map) · [event-hub.md](event-hub.md) (streams & envelope) ·
[event-hub-agent-development.md](event-hub-agent-development.md) (self-hosted
consumers) · [ingestion.md](ingestion.md) · [query.md](query.md).
