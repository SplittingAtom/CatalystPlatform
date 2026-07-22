# Cycle 0 UI Core Web Vitals — Summary

Tool: Playwright (chromium), authenticated via `catalyst_token` cookie. `load` +
3.5 s settle (app polls forever → `networkidle` never fires). Raw: `cwv.json`.

## Cold-load, desktop (1366×768, no CPU throttle)

| Page | LCP | FCP | CLS | TBT | Rating |
|------|-----|-----|-----|-----|--------|
| P1 landing | 164 | 164 | 0.001 | 0 | good |
| P2 projects | 100 | 100 | **0.125** | 0 | CLS needs-improvement |
| P3 project | 112 | 112 | 0.001 | 0 | good |
| P4 runtimes | 240 | 92 | 0.001 | 0 | good |

## Cold-load, mobile (390×844, 4× CPU throttle)

| Page | LCP | FCP | CLS | TBT | Rating |
|------|-----|-----|-----|-----|--------|
| P1 landing | 88 | 88 | 0 | 12 | good |
| P2 projects | 100 | 100 | 0 | 15 | good |
| P3 project | 124 | 124 | 0 | 18 | good |
| P4 runtimes | 300 | 84 | 0 | 8 | good |

(ms; CLS unitless. Warm values in `cwv.json` — similar.)

## Interpretation (important)
- **Lab CWV is good** because the app is CSR with skeletons: the largest
  above-the-fold element (a skeleton) paints in <300 ms. TBT≈0 confirms the lean
  bundle (only `lucide-react`/`next`/`react`; hand-rolled SVG sparklines).
- **This understates real perceived latency.** LCP measures the skeleton, not the
  data. The data behind every screen is fetched client-side and is **gated by the
  backend**, which degrades to 1–8 s p95 under load (see `../backend/ANALYSIS.md`).
  So the dominant UI-perceived cost is (a) backend latency and (b) steady-state
  polling/SSE fan-out — not first paint.
- **CLS on P2 desktop (0.125, needs-improvement):** rows fill asynchronously
  (`getProjects` per row) and push content down. Reserve sized boxes / stable
  row heights. Only reproduces on desktop layout.
- **INP:** not reliably captured by the scripted interaction (recorded 0 — a
  harness limitation, not a true 0). TBT≈0 and the lean bundle suggest INP is low
  in practice; treat INP as *n/a this cycle* and prioritize the steady-state SSE
  render cost (P4 metrics modal: 7 streams × 2 renders/frame) qualitatively.

## UI target metrics carried forward
- P2 desktop CLS (0.125 → <0.1).
- P4 steady-state: SSE stream count + renders/frame (structural, measured by
  code inspection + network request count, not lab LCP).
- Backend-gated data latency is tracked in the backend suite, not here.
