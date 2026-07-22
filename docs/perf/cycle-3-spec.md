# Cycle 3 Spec — UI Steady-State

**Author:** Catalyst Foundry Perf Agent · **Status:** review · **Branch:** `perf/cycle-3`

## Problem
The backend now serves in tens of ms (Cycles 1–2), so the largest remaining
*user-perceived* cost is UI steady-state, not first paint (lab CWV is already
good). Cycle 0 review + measurement found:
- **Pollers run in background tabs.** Every `setInterval` poller (cluster tiles
  5 s, runtimes list 8 s, per-row sparklines 5 s, git badges 60 s) keeps firing
  when the tab is hidden. Baseline measured: P1 6 req/30 s and P4 10 req/30 s
  **identical foreground vs hidden**.
- **P4 metrics modal** does 2 `setState` per SSE frame per stream (2 renders),
  has a dead `dataRef`, and no reconnect (a dropped stream freezes the card).
- **P2 CLS 0.125** (desktop): a "Loading…" line swaps to a project grid.

## Changes
- **T11 — `usePolling` hook + adoption.** Visibility-aware interval polling that
  pauses when `document.hidden` and refreshes immediately on return; adopted in
  cluster-tiles (5→10 s), runtimes list, MiniSparks (5→10 s), git-badge,
  InstanceSparklines (5→10 s), logs/transitioning pollers.
- **T12 — P4 modal single-state.** Derive "current" from the series' last
  element → one state + one `setState` per frame (½ the renders); delete `dataRef`.
- **T13 — SSE reconnect/backoff** in `metrics-stream.ts` (capped exponential).
- **T14 — P2 CLS** — reserve `min-h` on the projects container while loading.

## Expected deltas
- P1/P4 **hidden** /bff requests: ~6–10/30 s → **0** (background tabs idle).
- P1/P4 **foreground**: cluster tiles + sparklines halved (5→10 s interval).
- P4 modal renders per frame halved; sparkline survives transient stream drops.
- P2 CLS 0.125 → < 0.1.

## Acceptance criteria
- **AC1** P1 and P4 hidden-tab /bff requests = 0 over a 30 s window.
- **AC2** P1 foreground /bff requests reduced ≥ 30 % (5→10 s cluster-tile poll).
- **AC3** P2 desktop CLS ≤ 0.1 (from 0.125); other CWV not regressed.
- **AC4** App typechecks; existing behavior preserved (data still refreshes on
  focus; live sparklines still append).

## Risks
- `usePolling` firing immediately on visibility-return is intended (fresh data).
- CLS `min-h` is cosmetic; verify it doesn't over-reserve on populated pages.

## Out of scope
Backend SSE multiplexing (one stream for all metrics) needs a compute endpoint —
noted as a follow-up; this cycle is UI-only (single UI image deploy).
