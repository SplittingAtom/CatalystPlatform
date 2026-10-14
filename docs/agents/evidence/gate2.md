# Gate 2 evidence — Catalyst Agents Phase 2 (Control plane)

Date: 2026-10-01 · branch feat/catalyst-agents @ `64fe2d6` · images: api@sha256:a7073227… (compute/api/scheduler-worker digest-pinned), agent image v12 · all calls through the BFF (`https://foundry.atom.splittingatom.io/bff`)

Gate 2 = Critical Mass items 1, 2, 3, 6 via API, including the PV-delete rebuild and a cross-tenant probe returning 0 rows.

| Item | Result | Evidence |
|---|---|---|
| 1. Ten users across two workspaces chat concurrently on their own pods; each sees only their sessions; cross-tenant probe = 0 rows | PASS | `verify-gate2-item1.sh` (output below): 10 fresh test users (g2u01–g2u10), 5 in `foundry-demo` + 5 in `analytics-team`, 10 distinct pods, 10 concurrent turns all `turn.started → text.delta → turn.end` in 57 s (5 cold starts via `runtime.waking`), each `GET sessions` lists only the caller's rows, user 1 → another user's pod 403 (same and other workspace), another user's session id on own pod 404, turn on another pod 403, search returns only own hits; SQL: 5 users/5 sessions per workspace, 0 rows with a message principal ≠ session principal, user 1's tenant predicate sees 1 of 10 sessions |
| 2. Week-old session on a hibernated pod lists/searches instantly, opens with the wake state, resumes, forks; PV deleted → history survives, Pi JSONL rebuilt | PASS | `record.md` (6ab42b01): list/search with the pod stopped (no wake, no `agent.runtime.woke`), turn on the stopped pod → `runtime.waking` then resumed context, PVC deleted → `session_file: rebuilt` from Postgres and the agent still recalled the earlier fact, fork from a mid-session message with parent chain intact; `materializer.md` (45224610) repeats the PVC-delete wake with the agent set + settings materialized |
| 3. Personal agent from Lake Analyst → publish to the workspace → another member uses it; the session pins its version while the author edits | PASS | `definitions.md` (2d1c96e0): admin forks the gallery Lake Analyst into a personal agent, publishes `narwhal-helper` to `foundry-demo`, member claude@ lists and runs it on their own pod; the session keeps `agent_version` v1 while the author publishes v2–v4; non-member 403; deleted version → 409 fail-closed |
| 6. `ask-on-write` prompts on a lake INSERT even for a user in `auto`; approve-and-remember creates a `tool_rules` row; a pending approval left past the TTL expires, the call is denied, the turn ends visibly; `agent.tool.*` on `events:compute` | PASS | `approvals.md` (7c0c73f9): `auto` + `query_sql` INSERT → `approval.requested` (reason shared-lake write), remember → `tool_rules user:allow:bash` and the next call unprompted, TTL (45 s stand-in for 1 h) → `approval.expired`, `turn.end status=expired`, row `expired`, file not created, exactly one `agent.tool.expired`; `agent.tool.approved|denied` observed earlier in the same run |

Capacity note: ten extra 1 CPU / 1 Gi agent pods scheduled without warnings across the four nodes; compute1's root disk hit 88 % from the day's api image builds and was pruned to 62 % (known DiskPressure gotcha). The ten pods were stopped afterwards (PVCs kept); the test users stay for Gate 3.

## Item 1 output
```
=== 1. create ten test users (GoTrue admin from inside the api pod; passwords never printed) ===
1:422 2:422 3:422 4:422 5:422 6:422 7:422 8:422 9:422 10:422 
=== 2. login, sync into the app DB, GBAC group agents-e2e ===
1:tok=539 uid=0b53eabb group=400 2:tok=539 uid=994f4eda group=400 3:tok=539 uid=f4fac364 group=400 4:tok=539 uid=ccf85f2b group=400 5:tok=539 uid=1bfd54f2 group=400 6:tok=539 uid=41c84209 group=200 7:tok=539 uid=44e7f1c3 group=200 8:tok=539 uid=ee49ef7f group=200 9:tok=539 uid=244e4a21 group=200 10:tok=539 uid=dc60245c group=200 
=== 3. Forgejo shadow users (reconcile) + org team membership ===
reconcile: 200
g2u01:204 g2u02:204 g2u03:204 g2u04:204 g2u05:204 g2u06:204 g2u07:204 g2u08:204 g2u09:204 g2u10:204 
=== 4. ensure one agent pod per (user, workspace) ===
1:e9cef589 2:15b83633 3:0c09e18e 4:a39218b3 5:d7402dbe 6:55faa601 7:7c14e9bb 8:2b055fdd 9:33f39b27 10:412e02b4 
pods per user/workspace (distinct): 10
=== 5. ten concurrent turns (each pod wakes/starts) ===
all turns returned in 57s
  1 foundry-demo: turn.started text.delta turn.end | user 1 online
  2 foundry-demo: turn.started text.delta turn.end | user 2 online
  3 foundry-demo: turn.started text.delta turn.end | user 3 online
  4 foundry-demo: turn.started text.delta turn.end | user 4 online
  5 foundry-demo: turn.started text.delta turn.end | user 5 online
  6 analytics-team: runtime.waking turn.started text.delta turn.end | user 6 online
  7 analytics-team: runtime.waking turn.started text.delta turn.end | user 7 online
  8 analytics-team: runtime.waking turn.started text.delta turn.end | user 8 online
  9 analytics-team: runtime.waking turn.started text.delta turn.end | user 9 online
  10 analytics-team: runtime.waking turn.started text.delta turn.end | user 10 online
running agent pods: 11
=== 6. each user lists only their own sessions ===
  1: 2 [None]
  2: 2 [None]
  3: 2 [None]
  4: 2 [None]
  5: 2 [None]
  6: 1 [None]
  7: 1 [None]
  8: 1 [None]
  9: 1 [None]
  10: 1 [None]
=== 7. cross-tenant probes ===
user 1 → user 2's pod sessions (same workspace): 403
user 1 → user 6's pod sessions (other workspace): 403
user 1 → user 2's session id on user 1's pod: 404
user 1 → a turn on user 6's pod: 403
user 1 search across the record: 2 hits; all mine: True
SQL: gate2 sessions by (workspace, user): analytics-team:5 users/5 sessions foundry-demo:5 users/5 sessions 
SQL cross-tenant probe (a user id attached to a session that is not theirs): 0 rows
SQL: sessions visible to user 1 via the repo predicate vs total gate2 sessions: 1 / 10
=== 8. cleanup: stop the ten pods (users + records kept for Gate 3) ===
200 200 200 200 200 200 200 200 200 200 
```
