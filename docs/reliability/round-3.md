# Round 3 — Perceived readiness latency (list-refresh + ready event)

Deployed 2026-07-26 (digest `75429cdf…`, source commit `499d094`).
Tickets: WS `a57c4a44` (list endpoint never reconciles), WS `e943a2ab`
(no `compute.runtime.ready` event).

## Root causes fixed

1. **UI grid lag**: the portal grid polls `GET /runtimes` every 5s while a
   runtime spins up, but only `GET /runtimes/{id}` and the 60s reconciler
   tick reconciled status — a runtime ready in ~20s displayed `provisioning`
   for up to a minute. The list endpoint now opportunistically refreshes
   transitional rows (pending/provisioning/starting/stopping), bounded to 5,
   concurrent, fail-soft.
2. **No readiness event**: every lifecycle verb was published except the one
   users wait for. `compute.runtime.ready` is now published on the
   provisioning→ready transition (verified live on `events:compute`).

## Measured delta — UI-perceived time-to-ready (list-source pass, N=10)

| Runtime | Baseline p50/p95 | After p50/p95 |
|---|---|---|
| jupyterlab | 35.4 / 63.8s | 22.3 / 23.5s |
| claude-code | 41.5 / 55.6s | 20.0 / 44.7s¹ |
| code-server | 45.7 / 57.7s | 19.9 / 20.9s |
| opencode-tui | 41.9 / 51.8s | 20.3 / 52.0s¹ |
| opencode-web | 23.1 / 41.7s | 20.3 / 20.8s |

¹ Single-attempt tails (p95 = max at n=10) on exactly the two images rebuilt
in Round 2 — cold node pulls (transitions show one clean provisioning→ready
jump; same magnitude as those images' Round-2 detail-source `max`). Not
display lag: perceived status now tracks actual pod readiness within one
5s grid poll (p50 ≈ the ~20s actual time-to-ready everywhere).

## No-regression (frozen contract, same deploy)

- Create pass 100/100, p50 19.8–22.9s, p95 20.4–23.8s — indistinguishable
  from Rounds 0–2.
- Lifecycle pass 148/150. The **2 failures are not Round-3 regressions**:
  both are `create-rejected` with `NamespaceTerminating` 403s — a
  pre-existing orphan-cleanup TOCTOU the harness caught twice today
  (2/350 creates), diagnosed and fixed as **Round 4** (WS `ddd24fe3`).
- Unit suite 2045 → 2049 green.

## Kept / reverted

All kept.
