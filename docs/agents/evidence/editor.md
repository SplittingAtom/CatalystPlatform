# Agent editor + Settings evidence — ticket 5afdf9e0

Date: 2026-10-01 · commits 75e9589 / a7e2299 / 810729b (spec dcc35c1) · workspaces-app@sha256:f5a7c752… (digest-pinned; api/bff unchanged) · browser run with two test members of `foundry-demo`: g2u01 (author) and g2u02 (colleague), Playwright 1.61 against https://foundry.atom.splittingatom.io

Spec: `apps/workspaces/e2e/agents-editor.spec.ts` (`CATALYST_E2E_EMAIL/PASSWORD` + `CATALYST_E2E_EMAIL2/PASSWORD2`). Earlier runs on the same build hit the catalyst-api login limiter (5/min per IP) when run back-to-back; the clean run after a pause:

```
  ✓  1 e2e/agents-editor.spec.ts:36:5 › ac-1: fork the gallery Lake Analyst, publish it, and a colleague uses it in a session (8.0s)
  ✓  2 e2e/agents-editor.spec.ts:70:5 › ac-2: the Settings page shows provenance per field and a per-workspace override persists (4.0s)
  ✓  3 e2e/agents-editor.spec.ts:95:5 › ac-3: invalid frontmatter shows inline errors and blocks save; the server agrees (755ms)
  3 passed (13.4s)
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Create → publish → another member uses the agent, through the UI | PASS | g2u01 forked the gallery Lake Analyst in `/agents/editor` (slug/name/prompt edited), **Create**d it as a personal agent, **Publish**ed it to `foundry-demo` (toast + it appeared under *Shared in workspace*); g2u02 saw it in the Agents rail, pressed **Use**, which opened a session pinned to it, and the agent answered with its unique marker (`AGENT-<tag> ONLINE`) — `editor/editor-ac1-published.png`, `editor/editor-ac1-colleague-uses.png` |
| ac-2 Settings page shows provenance per field and persists per-workspace overrides | PASS | `/agents/settings` rendered every field with a provenance badge (platform / inherited from workspace / your default / your override); switching on *Override for foundry-demo only* and choosing `ask-all` wrote the user-workspace level (`Saved for foundry-demo`), the badge flipped to *your override for this workspace* and survived a reload with the toggle checked; unchecking cleared the override (badge back to inherited) — `editor/editor-ac2-provenance.png` |
| ac-3 Invalid frontmatter shows inline errors before save | PASS | `Not A Slug`, an empty name and `catalyst/nope` produced inline errors under the fields (slug rule, name required, alias not in the gateway catalog) with **Create** disabled, before any request; valid values re-enabled it — `editor/editor-ac3-inline-errors.png` (the control plane's own 422 for the same alias is in definitions.md) |

Unit/build: vitest 73 (draft validation mirrors `AgentFrontmatter`/`DefinitionIn`, conversions, fork naming, dirty check; form errors, provenance badges, rail actions), `tsc` + `next build` clean.

Review fixes (code-reviewer, no HIGH): tool globs split on newlines only; validation judges trimmed values; the load effect no longer re-runs on a late identity fetch (the first run showed typed fields being reset); the editor follows the saved row after a save; Publish saves unsaved edits first ("Save & publish"); settings loads/writes are sequenced per workspace with controls disabled in flight and the toggle rolled back on a failed clear; the user-settings level is read from its `{level, workspace_ref, settings}` envelope.
