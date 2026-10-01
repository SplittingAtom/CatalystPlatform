# Catalyst Agents — RUN LEDGER

Agent id for Hadron: `claude-fable-agents`. Branch: `feat/catalyst-agents` (from main @ 63ac5b9). Spec: `fc2ee8af-a1ea-4429-96ba-f05f17c51fc7` (Hadron project WS).

## Status
- **Phase:** 1 (Substrate)
- **Active ticket:** none (e6cf22fd complete → in_review)
- **NEXT ACTION:** claim `751b402f` (Agent Runtime type): light up the `agent` enum for the Pi runtime — no editor/ingress, 30-min idle hibernate, `always_on`, `agent.runtime.woke|hibernated` events; drop the Project requirement for persistent Pi agents (D2: pod per (user, workspace)); api image rebuild + digest-pin api/compute/scheduler-worker.

## Phase 1 tickets
| id | title | status |
|---|---|---|
| e6cf22fd | image + Container | in_review |
| 751b402f | Agent Runtime type | ready |
| 1b39b744 | Pi RPC driver | ready |
| cc1ee5af | protocol + BFF proxy | ready |

## Decisions taken unattended
- 2026-10-01 e6cf22fd: Container is a seeded builtin row (API cannot set supported_types); migration needs `SET search_path TO compute, public;`.
- 2026-10-01 e6cf22fd: adapter shipped as single-file COPY lines (Kaniko has no context; seed inliner rewrites them). Keep every COPY single-file.
- 2026-10-01 e6cf22fd: Pi config rendered at boot into ephemeral `/opt/pi/agent` with `$VAR` credential refs; sessions on PV at `/home/workspace/.pi/sessions`; `defaultProjectTrust: always` (RPC can't prompt; skills/memory are trust-gated project resources).
- 2026-10-01 e6cf22fd: Pi pinned 0.99.2; GET /compute/runtimes* through catalyst-api returns 200 with an EMPTY body (proxy quirk) — read the DB or hit compute in-cluster for status.

## Blocked items
(none)

## Evidence log
- e6cf22fd: Kaniko build v1 → `workspace-catalyst-agent-pi@sha256:3e55e49f…` (v1 active); compute1 `docker inspect`/`history` clean; live pod `ws-3ee4a47057` /healthz ok pi 0.99.2, in-cluster svc reachable from api pod, no Ingress, external 404; no plaintext key in /opt/pi/agent. Smoke instance deleted.
- e6cf22fd: commit bfe268e; adapter tests 37 pass / 96% cov (`.venv/bin/python -m pytest docker/compute-runtimes/catalyst-agent-pi/adapter/tests --rootdir=docker/compute-runtimes/catalyst-agent-pi/adapter -c /dev/null -o asyncio_mode=auto`); root `tests/unit/test_catalyst_agent_pi_image.py` 8 pass; migration applied live → row fdd4c924 `{agent}`.
