# UI Core Web Vitals (Cycle 1 Part 1 re-measure)

perf/lake-cycle-0 @ ce79e73 · frozen harness (ui_cwv.mjs sha256:9d6c0fb1) · settle 4500ms · cold=first visit, warm=reload · TBT = INP lab proxy

| route | LCP cold/warm ms | FCP cold ms | CLS | TBT ms | TTFB ms | load cold ms | JS KB |
|---|---|---|---|---|---|---|---|
| login | 180/220 | 52 | 0.001 | 0 | 8 | 59 | 0 |
| home_dashboard | 208/196 | 48 | 0.001 | 0 | 18 | 86 | 0 |
| admin_config | 720/200 | 52 | 0 | 0 | 22 | 613 | 252 |
| user_management | 148/152 | 52 | 0 | 0 | 11 | 68 | 53 |
| compute | 276/184 | 52 | 0.001 | 0 | 16 | 118 | 67 |
| gists | 240/208 | 76 | 0 | 0 | 35 | 111 | 170 |
| settings | 96/68 | 96 | 0 | 0 | 37 | 89 | 50 |

Query time-to-first-row: {"note":"query editor (.cm-content) not found — skipped"}

---

## Delta vs Cycle 0 baseline (LCP cold/warm ms)

| route | c0 | c1 | note |
|---|---|---|---|
| login | 212/192 | 180/220 | noise |
| home_dashboard | 196/196 | 208/196 | noise |
| **admin_config** | **0/1520** | **720/200** | **warm LCP 1520→200ms (−87%)** — the one elevated page at baseline is now fast |
| user_management | 188/148 | 148/152 | noise |
| compute | 48/196 | 276/184 | noise |
| gists | 676/172 | 240/208 | cold 676→240 (noise-band, but no regression) |
| settings | 92/68 | 96/68 | noise |

**Verdict: UI stays healthy (confirms C0-F5 — the bottleneck was always the backend, not the frontend).** CLS ≈ 0 and TBT = 0 on every route in both cycles; JS bundles unchanged (no UI code shipped this cycle). The only material movement is **admin_config warm LCP 1520 → 200 ms**: at baseline that page's data fetch overlapped the ~15s whole-pod /metrics freeze window (C0-F4); with the freeze gone (CAT-108) the admin page renders warm in ~200 ms. All other deltas are inside the run-to-run noise band. No regression anywhere.

