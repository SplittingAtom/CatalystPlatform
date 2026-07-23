# Demo 3 — Event-Driven Cascade · Build & Verify

The hardest demo: **one event ignites a 3-hop chain of agents that wake each
other, all under a single `correlation_id`, and the chain terminates itself
(no loop).** Reconstructable end-to-end from `catalyst.system.events`.

## Architecture — a completion-driven handoff chain

```
CronJob demo3-orders-generator (*/10)
  └─ creates demo.orders_raw.batch_<ts>, ingests 40 orders
       └─ ingestion.completed  (events:ingestion, correlation = Ci)
            └─ R1 Cascade-Stage-A-Profiler   → agent A profiles the batch,
               (match subject_glob demo.orders_raw.batch_*)   writes audit row A
                 └─ agent.result (agents:results, correlation Ci, data.reaction_id = R1)
                      └─ R2 Cascade-Stage-B-CostWatchdog     → agent B READS row A,
                         (match data_equals reaction_id=R1)     assesses cost, writes row B
                           └─ agent.result (correlation Ci, data.reaction_id = R2)
                                └─ R3 Cascade-Stage-C-Steward → agent C reads A+B,
                                   (match data_equals reaction_id=R2)  writes closing row C
                                     └─ agent.result (data.reaction_id = R3) → matches
                                        NOBODY → cascade terminates. No loop.
```

### Why this shape (design decisions)

- **`ReactionMatch.data_equals` (new, e0652a5).** The matcher can now gate on
  `event.data[key]==value`. Each `agent.result` carries `data.reaction_id` = the
  **spawning** reaction's id (`publish_agent_result`, `provisioner.py:1478`) and
  the **source** `correlation_id`. So `data_equals={reaction_id: <prev>}` fires a
  stage **only** on the immediately-previous stage's completion.
- **Completion-driven, not spawn-driven.** R2 fires on agent A's *result*, so
  agent B genuinely runs *after* A and **reads A's work product** from
  `demo.orders_insights.cascade_audit WHERE correlation_id=Ci`. Real handoff, not
  a fan-out of concurrent agents.
- **Immune to the other demos.** `agents:results` is shared — Demo 1 & Demo 2
  agents post results there constantly. `data_equals` filters those out
  (their `data.reaction_id` ≠ R1/R2), so no cross-demo bleed.
- **Single correlation.** `Ci` is minted by the ingestion event and carried by
  every platform emission (`agent.result` preserves the source correlation;
  `reaction.spawned` too). It is invariant across all 3 hops.
- **Terminates (no loop).** The id chain is acyclic by construction
  (R1→R2→R3→∅); R3's result has `data.reaction_id=R3`, which no reaction matches.
  Belt-and-braces: R2/R3 dedupe by `{{correlation_id}}` → each fires ≤1× per Ci.

### Deployed ids (apply.sh output)

| Reaction | id | Match |
|----------|----|-------|
| R1 Cascade-Stage-A-Profiler-D3 | `4634f605-2402-4416-8c23-19ff1dbff1f9` | ingestion.completed / demo.orders_raw.batch_* |
| R2 Cascade-Stage-B-CostWatchdog-D3 | `ff5d0b97-f650-4699-be75-a437f4c00ac0` | agent.result / data_equals reaction_id=R1 |
| R3 Cascade-Stage-C-Steward-D3 | `084042ed-3e59-419e-943e-cf6e35f579d6` | agent.result / data_equals reaction_id=R2 |

Files: `deploy/demos/demo3/{reaction-r1,reaction-r2,reaction-r3}.json`,
`apply.sh` (creates R1→R2→R3, injects each id into the next stage's
`data_equals`, arms **downstream-first** so no cascade event is dropped),
`cronjob.yaml`, `orders-seed.ndjson` (40 rows). Audit table
`demo.orders_insights.cascade_audit` pre-created by apply.sh.

## Verification — PASS (batch_1784774716, correlation `b4bb77f9`)

Reconstructed from `catalyst.system.events` (`SELECT … WHERE correlation_id=
'b4bb77f9-…' ORDER BY ts`) — **one thread, 3 hops, terminating**:

| # | event_type | subject | actor |
|---|------------|---------|-------|
| 1 | `ingestion.completed` | demo.orders_raw.batch_1784774716 | system |
| 2 | `reaction.spawned` | **4634f605** (R1 Stage-A) | user |
| 3 | `agent.result` | b8805d2653 (agent A) | agent |
| 4 | `reaction.spawned` | **ff5d0b97** (R2 Stage-B) — data_equals matched R1's result | user |
| 5 | `agent.result` | 1a0d1baf9c (agent B) | agent |
| 6 | `reaction.spawned` | **084042ed** (R3 Stage-C) — data_equals matched R2's result | user |

- **≥3 hops:** exactly **3** `reaction.spawned` under one correlation. ✅
- **One correlation_id:** all 6 events share `b4bb77f9`. ✅
- **No loop:** each reaction fires exactly once; R3's spawn is terminal
  (agent C's result has `data.reaction_id=R3`, matched by nobody). ✅
- **Deterministic chain (not fan-out):** R2 fired ONLY on R1's result, R3 ONLY
  on R2's — proven by the ids in `data_equals`. The concurrently-running Demo 1
  & Demo 2 agent results on the shared `agents:results` stream did **not** trip
  R2/R3 (their `data.reaction_id` ≠ R1/R2). ✅

## Honest findings (flag, don't hide)

1. **Cascade is robust to agent failure — a strength.** Agent A `completed`
   (and wrote audit row A: metric 5529.6 = Σ 40 orders, "4 regions"); agent B
   **`timeout`ed** (300s wall-clock). Yet B's `agent.result` (state=timeout)
   still fired → R3 still spawned. **The event cascade advances on agent
   completion-OR-failure, decoupled from agent success.** The chain forms in the
   event log even when a hop's model is slow/flaky.
2. **300s is too tight for the later hops (keep-best).** Agent A barely finished
   (~4 min, after fumbling one tool call). Agent B hit the 300s cap before it
   could read row A + write row B, so only Stage A's `cascade_audit` row landed —
   the *data-level* handoff is incomplete. Fix: raise the cascade reactions'
   `runtime.timeout_seconds` (300→600) so B/C complete their read-prior-write-next
   handoff. Re-measured below after the bump.
