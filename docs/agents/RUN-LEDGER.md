# Catalyst Agents — RUN LEDGER

Agent id for Hadron: `claude-fable-agents`. Branch: `feat/catalyst-agents` (from main @ 63ac5b9). Spec: `fc2ee8af-a1ea-4429-96ba-f05f17c51fc7` (Hadron project WS).

## Status
- **Phase:** 1 (Substrate)
- **Active ticket:** `cc1ee5af` protocol + BFF proxy (claimed 2026-10-01)
- **NEXT ACTION:** compute session routes in services/compute/agents.py (+ core/compute/agent_sessions.py SSE relay: compute mints session ids, ensures them on the pod via idempotent POST /sessions {id}, prepends runtime.waking on cold start, records runs from turn.end usage, budget guards) and BFF /agents/* thin proxy with SSE relay; tests (httpx.MockTransport); deploy api image (digest-pin api/compute/scheduler-worker) + BFF image; rebuild agent image v4 (adapter accepts ids); verify ac-1..3 via curl through BFF; then Gate 1 evidence + promote phase 2.

## Phase 1 tickets
| id | title | status |
|---|---|---|
| e6cf22fd | image + Container | in_review |
| 751b402f | Agent Runtime type | in_review |
| 1b39b744 | Pi RPC driver | in_review |
| cc1ee5af | protocol + BFF proxy | in_progress |

## Decisions taken unattended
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
- 1b39b744: commits 3ffe3b1/091fd87/10d6e75/+ids; image v3 (Kaniko, gzip-inlined seed); live ac-1..3 on pod 0f7830f4 against catalyst/code — see Hadron ticket verification; evidence file scratchpad verify-driver.out.
- 751b402f: commits a014680 + 5bed8a9; api@sha256:ff2b0fdc deployed; live pod 0f7830f4 (`agent--foundry-demo--admin-splittingatom-com--41859be7`, ns catalyst-ws-4255d26561) — ensure idempotent, no Ingress, 1-min idle hibernate (PVC kept) → agent.runtime.hibernated, /agents/{id}/chat woke it in 21s → agent.runtime.woke{wake_ms:20849}. Pod kept for driver testing (idle reset to 30).
- e6cf22fd: Kaniko build v1 → `workspace-catalyst-agent-pi@sha256:3e55e49f…` (v1 active); compute1 `docker inspect`/`history` clean; live pod `ws-3ee4a47057` /healthz ok pi 0.99.2, in-cluster svc reachable from api pod, no Ingress, external 404; no plaintext key in /opt/pi/agent. Smoke instance deleted.
- e6cf22fd: commit bfe268e; adapter tests 37 pass / 96% cov (`.venv/bin/python -m pytest docker/compute-runtimes/catalyst-agent-pi/adapter/tests --rootdir=docker/compute-runtimes/catalyst-agent-pi/adapter -c /dev/null -o asyncio_mode=auto`); root `tests/unit/test_catalyst_agent_pi_image.py` 8 pass; migration applied live → row fdd4c924 `{agent}`.
