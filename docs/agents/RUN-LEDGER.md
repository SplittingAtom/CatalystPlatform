# Catalyst Agents — RUN LEDGER

Agent id for Hadron: `claude-fable-agents`. Branch: `feat/catalyst-agents` (from main @ 63ac5b9). Spec: `fc2ee8af-a1ea-4429-96ba-f05f17c51fc7` (Hadron project WS).

## Status
- **Phase:** 2 (Control plane) — Gate 1 PASSED 2026-10-01 (evidence: docs/agents/evidence/gate1.md; Hadron note on cc1ee5af)
- **Active ticket:** `7c0c73f9` approval pipeline (claimed 2026-10-01)
- **NEXT ACTION:** 7c0c73f9 — D9 pipeline: compute assembles a per-session policy (mode from effective settings, tool_rules platform→workspace→user, ask floor, TTL) into the turn spec; adapter writes `<agent_dir>/policy/<session>.json` before each turn; extension `catalyst-approval.ts` evaluates platform deny → workspace deny/ask → annotation risk → user allow → ask (modes ask-on-write/ask-all/auto; lake DDL/DML via query_sql always asks; headless auto denies); compute records approval_requests (HMAC(args) with AGENTS_APPROVAL_HMAC_KEY, TTL AGENTS_APPROVAL_TTL_SECONDS=3600) on approval.requested, verifies the hash on POST /responses (mismatch → 409), approve-and-remember writes a tool_rules allow row + updates the pod policy, expiry → denied + visible turn end + agent.tool.expired; events agent.tool.approved|denied|expired on events:compute; compute sweep expires orphans. Then 45224610 materializer.

## Phase 1 tickets
| id | title | status |
|---|---|---|
| e6cf22fd | image + Container | in_review |
| 751b402f | Agent Runtime type | in_review |
| 1b39b744 | Pi RPC driver | in_review |
| cc1ee5af | protocol + BFF proxy | in_review |

## Phase 2 tickets
| id | title | status |
|---|---|---|
| 518a13c8 | schema | in_review |
| 6ab42b01 | session record | in_review |
| 2d1c96e0 | agent definitions | in_review |
| cd20ee52 | settings | in_review |
| 7c0c73f9 | approval pipeline | in_progress |
| 45224610 | materializer | ready |

## Decisions taken unattended
- 2026-10-01 cd20ee52: Workspace admin = Forgejo org owner (super-admin bypass); the effective default model applies to unpinned sessions and to definitions without a model; the live Pi process follows a model change via set_model per turn (prompt changes only apply at spawn — pins are immutable anyway).
- 2026-10-01 2d1c96e0 review: definition reads gated on membership; missing pinned version fails closed (409).
- 2026-10-01 2d1c96e0: 'contributor+' for publish/workspace agents = Forgejo org membership (Owners team or any org member); claude@ added to foundry-demo team `agents-members` (write) for E2E. Definition body is appended to Pi's system prompt (--append-system-prompt) rather than replacing it, so Pi's tool instructions stay intact; tools allow/deny + approval mode are enforced by the approval extension (7c0c73f9), not the CLI.
- 2026-10-01 518a13c8: tenant column is `workspace_ref` (Foundry org slug, the platform's identifier) not a workspace_id UUID; gallery/catalog/platform rows carry no tenant. Fresh-install init chain has 3 pre-existing failures (06/16/18) → ticket e88f40c9.
- 2026-10-01 6ab42b01: forks happen in the record (copy ancestry) and the pod rebuilds the child's Pi session from the record on first turn — no pod /fork call; approvals/turn events are record-only (not model context).
- 2026-10-01 1b39b744: Pi RPC mode is single-active-session per process (prompt/switch_session), so "one Pi process hosts many sessions" cannot interleave turns concurrently. Driver runs ONE `pi --mode rpc` subprocess PER ACTIVE SESSION inside the one per-user pod (lazily spawned, idle-reaped, bounded by FOUNDRY_PI_MAX_PROCESSES); sessions resume via `--session <id>` from the PV. Satisfies ac-3 (true interleaving, no cross-talk) within the per-(user, workspace) pod topology (D1/D2). Flagged on the ticket.
- 2026-10-01 751b402f: agents idle on RUNS not CPU (long turns are network-bound; CPU-idle would hibernate mid-turn). Development keeps the CPU reaper.
- 2026-10-01 751b402f: persistent agents accept `workspace_ref` instead of a Project (D2 pod per (user, workspace)); Applications/Models unchanged. Deterministic pod name `agent--<ws>--<principal>`; `POST /agents/ensure` is the find-or-create primitive the session routes will use.
- 2026-10-01: `tests/unit/test_auth_cache.py` (8 tests) fails only when run after other files (asyncio event-loop ordering) — pre-existing, passes alone; not touched.
- 2026-10-01 e6cf22fd: Container is a seeded builtin row (API cannot set supported_types); migration needs `SET search_path TO compute, public;`.
- 2026-10-01 e6cf22fd: adapter shipped as single-file COPY lines (Kaniko has no context; seed inliner rewrites them). Keep every COPY single-file.
- 2026-10-01 e6cf22fd: Pi config rendered at boot into ephemeral `/opt/pi/agent` with `$VAR` credential refs; sessions on PV at `/home/workspace/.pi/sessions`; `defaultProjectTrust: always` (RPC can't prompt; skills/memory are trust-gated project resources).
- 2026-10-01 e6cf22fd: Pi pinned 0.99.2; GET /compute/runtimes* through catalyst-api returns 200 with an EMPTY body (proxy quirk) — read the DB or hit compute in-cluster for status.

## Blocked items
(none)

## Evidence log
- cd20ee52: commit 08fe510; live ac-1..3 via BFF — docs/agents/evidence/settings.md (test settings levels reset to null afterwards).
- 2d1c96e0: commits e2b81b4/c827095; live ac-1..3 via BFF — docs/agents/evidence/definitions.md. Test fixtures kept for later gates: Forgejo team foundry-demo/agents-members (claude), GBAC group agents-e2e (workspaces:contributor, claude); claude's pod 3dc2bf53.
- 6ab42b01: commits d0e1ef3/81fa2f6/77bf368; live ac-1..3 via BFF — docs/agents/evidence/record.md. Found+fixed: resume wedged on a deleted PVC (now recreated idempotently).
- 518a13c8: commit 4681ab1; fresh postgres:15-alpine on compute1 + live apply; integration test 4 pass (cross-tenant probe 0); GIN tsv index.
- cc1ee5af: commits 62c6d50/59757d2/ac334f5; api@7ba905df, bff@40183c75, agent v4; Gate 1 PASS through the BFF — docs/agents/evidence/gate1.md. Known phase-1 quirk: a pod-side 409 during a turn surfaces as an `error` event (status 409) inside the 200 SSE stream.
- 1b39b744: commits 3ffe3b1/091fd87/10d6e75/+ids; image v3 (Kaniko, gzip-inlined seed); live ac-1..3 on pod 0f7830f4 against catalyst/code — see Hadron ticket verification; evidence file scratchpad verify-driver.out.
- 751b402f: commits a014680 + 5bed8a9; api@sha256:ff2b0fdc deployed; live pod 0f7830f4 (`agent--foundry-demo--admin-splittingatom-com--41859be7`, ns catalyst-ws-4255d26561) — ensure idempotent, no Ingress, 1-min idle hibernate (PVC kept) → agent.runtime.hibernated, /agents/{id}/chat woke it in 21s → agent.runtime.woke{wake_ms:20849}. Pod kept for driver testing (idle reset to 30).
- e6cf22fd: Kaniko build v1 → `workspace-catalyst-agent-pi@sha256:3e55e49f…` (v1 active); compute1 `docker inspect`/`history` clean; live pod `ws-3ee4a47057` /healthz ok pi 0.99.2, in-cluster svc reachable from api pod, no Ingress, external 404; no plaintext key in /opt/pi/agent. Smoke instance deleted.
- e6cf22fd: commit bfe268e; adapter tests 37 pass / 96% cov (`.venv/bin/python -m pytest docker/compute-runtimes/catalyst-agent-pi/adapter/tests --rootdir=docker/compute-runtimes/catalyst-agent-pi/adapter -c /dev/null -o asyncio_mode=auto`); root `tests/unit/test_catalyst_agent_pi_image.py` 8 pass; migration applied live → row fdd4c924 `{agent}`.
