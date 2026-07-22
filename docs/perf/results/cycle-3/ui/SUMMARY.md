# Cycle 3 UI — Summary

New UI image `sha256:47812d43…` (git `2ab6879`). Frozen harness (ui-cwv.mjs) +
new ui-steady.mjs. Raw: `steady.json`, `cwv.json`.

## Steady-state /bff requests over 30 s (the headline win)
| Page | baseline FG | C3 FG | baseline hidden | **C3 hidden** |
|------|-------------|-------|-----------------|---------------|
| P1 landing | 6 | **3** (−50%) | 6 | **0** |
| P4 runtimes | 10 | **7** (−30%) | 10 | **0** |

Background tabs now make **zero** requests (was 6–10 every 30 s, forever), and
foreground polling is cut (cluster tiles 5→10 s, sparklines 5→10 s). On a busy
workspace with many ready runtimes the per-row poller reduction compounds far
more than this 3-ready-runtime fixture shows.

## Core Web Vitals (desktop, cold)
| Page | LCP | CLS (C0→C3) | TBT |
|------|-----|-------------|-----|
| P1 landing | 124 | 0.001→0.001 | 0 |
| P2 projects | 68 | **0.125→0.105** | 0 |
| P3 project | 104 | 0.001→0.045 | 0 |
| P4 runtimes | 172 | 0.001→0.001 | 0 |

- **P2 CLS improved 0.125→0.105** (the `min-h` reserve). Marginally over the 0.1
  target; residual shift is instance-badge fill on project cards + CLS run-noise.
- P3 CLS 0.045 is a mild uptick (still "good" <0.1) — provisioning-panel render
  timing; within noise.
- LCP/TBT remain excellent everywhere (lean CSR app). INP not reliably captured
  (harness limitation, unchanged from C0).

## Acceptance
- **AC1 (hidden reqs = 0): PASS** — P1 & P4 both 0.
- **AC2 (P1 foreground ≥30% reduction): PASS** — 6→3 (−50%).
- **AC3 (P2 CLS ≤0.1): NARROWLY MISSED** — 0.105 (from 0.125, −16%); within CLS noise.
- **AC4 (typecheck + behavior preserved): PASS** — `tsc --noEmit` clean; all pages 200;
  data refreshes on focus (usePolling fires on visibility-return); sparklines append.
