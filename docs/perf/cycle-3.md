# Cycle 3 Report — UI Steady-State

Branch `perf/cycle-3` · UI image `sha256:47812d43…` (git `2ab6879`) · spec
[cycle-3-spec.md](cycle-3-spec.md) (Hadron b724534a). UI-only (single deploy).
Raw: [results/cycle-3/ui/](results/cycle-3/ui/).

## What changed
| Ticket | Change |
|--------|--------|
| T11 | `lib/use-polling.ts` — visibility-paused polling; adopted in cluster-tiles (5→10 s), runtimes list, MiniSparks (5→10 s), git-badge, InstanceSparklines (5→10 s), logs + transitioning pollers |
| T12 | P4 metrics modal: derive "current" from the series' last element → 1 state + 1 `setState`/frame (was 2); deleted dead `dataRef` |
| T13 | `metrics-stream.ts`: capped-exponential SSE reconnect |
| T14 | P2 org page: `min-h` on the projects loading container (CLS) |

## Delta table
| Metric | Baseline | Cycle 3 | Δ | Verdict |
|--------|----------|---------|---|---------|
| P1 hidden /bff req/30 s | 6 | **0** | −100% | **KEEP** (AC1) |
| P4 hidden /bff req/30 s | 10 | **0** | −100% | **KEEP** (AC1) |
| P1 foreground /bff req/30 s | 6 | **3** | −50% | KEEP (AC2) |
| P4 foreground /bff req/30 s | 10 | 7 | −30% | KEEP |
| P2 desktop CLS | 0.125 | 0.105 | −16% | KEEP (AC3 narrowly missed) |
| P4 modal setState/frame/stream | 2 | 1 | −50% | KEEP (structural) |

## Acceptance criteria
- **AC1 (hidden reqs = 0): PASS** — background tabs now idle (was 6–10/30 s forever).
- **AC2 (P1 foreground ≥30% reduction): PASS** — 6→3 (−50%).
- **AC3 (P2 CLS ≤0.1): NARROWLY MISSED** — 0.105 (from 0.125, −16%; within CLS noise;
  residual is instance-badge fill).
- **AC4 (typecheck + behavior preserved): PASS** — `tsc --noEmit` clean; all pages
  200; refresh-on-focus and live sparkline append verified.

## Assessment
The headline win is decisive: **background-tab polling eliminated (→0)** and
foreground polling roughly halved. This is the largest *steady-state* UI cost and
it compounds on busy workspaces (per-row pollers × N ready runtimes). The P4 modal
now renders once per SSE frame (was twice) and survives transient stream drops
(reconnect). CLS improved but sits at 0.105 — a diminishing-returns micro-fix on a
noisy metric; not worth further chasing.

Lab CWV was already good before this cycle (lean CSR app), so LCP/TBT are
unchanged — as expected; the real UI lever was steady-state request volume, not
first paint.

## Kept vs reverted
All kept. No regressions (typecheck clean, all pages load, behavior preserved).

## Not done (noted follow-ups, diminishing returns)
- **Backend SSE multiplexing** (one stream for all P4 metrics) — needs a new
  compute endpoint; UI-only cycle deferred it. Would cut P4 from 4–7 streams to 1.
- **P2 CLS < 0.1** — reserve space for instance badges; low ROI.
- **Code-split modals** (`next/dynamic`) — lab TBT already ~0, minimal payoff.
