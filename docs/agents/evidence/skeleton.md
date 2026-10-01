# Agents section skeleton evidence — ticket aec79f83

Date: 2026-10-01 · commits 5df4e31 / 12f41fd / d107162 / 3176e1d · workspaces-app@sha256:3aad501a…, workspaces-bff@sha256:8c368f18…, api@sha256:cdcd4e66… (all digest-pinned) · browser run as member claude@ (pod 3dc2bf53 hibernated beforehand) with Playwright 1.61 against https://foundry.atom.splittingatom.io

Spec: `apps/workspaces/e2e/agents-skeleton.spec.ts` (config `apps/workspaces/playwright.config.ts`; credentials via `CATALYST_E2E_EMAIL/PASSWORD`, search term via `AGENTS_E2E_SEARCH`). Sign-in = catalyst-api `/auth/login` JWT set as the `catalyst_token` cookie; the app's `establishSession` mints the BFF session.

```
  ✓  1 e2e/agents-skeleton.spec.ts:31:5 › ac-1: Agents is in the Foundry nav and the page renders with the tokens theme (1.6s)
  ✓  2 e2e/agents-skeleton.spec.ts:52:5 › ac-2: sessions list and search come from the record while the pod stays hibernated (1.6s)
  ✓  3 e2e/agents-skeleton.spec.ts:74:5 › ac-3: opening a session on a hibernated pod shows the waking state, then the reply streams (53.5s)
  3 passed (57.3s)
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Agents section reachable from Foundry nav with tokens theme applied | PASS | top-nav `Agents` link → `/agents` with `aria-current=page`; `html.dark` + `--primary` / `--glow-color` from packages/tokens resolve; presence indicator rendered — `skeleton/ac1-agents-section.png` |
| ac-2 Session list and search work with the pod hibernated | PASS | rail lists the record's sessions while presence says *hibernated*; full-text search narrows to the sessions whose messages hit (`ready`), a nonsense query shows "No sessions match.", clearing restores the list; presence still *hibernated* afterwards (browsing never woke the pod) — `skeleton/ac2-sessions-hibernated.png` |
| ac-3 Opening a session on a hibernated pod shows the waking state then streams | PASS | New session → hibernated hint → send → "Waking your agent…" banner (`runtime.waking`) → assistant text streams ("skeleton online"), usage footer "last turn completed", presence flips to *awake*, the rail shows the auto-title from the first message — `skeleton/ac3-waking.png`, `skeleton/ac3-streamed.png` |

Unit/build: vitest 32 (SSE parser, immutable turn reducer incl. record mapping, injected-fetch runTurn, agents client helpers, server-rendered components), `tsc --noEmit` clean, `next build` clean; root suite 2675 + BFF 110 (new `GET /agents/lookup`), compute auto-title test.

Design notes: browse paths use the read-only `GET /agents/lookup` (never provisions); `/agents/ensure` runs only from New session / first send. Lists and search are sequenced and debounced; session ids from the URL are validated; the rail shows the effective set (latest live version per family). Approval cards render status only — allow/deny/remember arrives with 0c3c9b67; the artifact pane is a placeholder for 6a7a0021.
