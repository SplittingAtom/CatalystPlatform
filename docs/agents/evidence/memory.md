# Memory files (D11) evidence — ticket acdd983d

Date: 2026-10-01 · commits cd3124d (core + compute + adapter + extension) / 6af67a8 (UI + BFF + spec) / 2bf2277 (review fixes) / 8629d16 (editor load gate) · api@sha256:a90ae657… (memory review fixes; re-pushed as 9f29d633… after the registry repair) (api + scheduler-worker + compute, digest-pinned), workspaces-bff@sha256:482ac474… (re-pushed 9cb14eab…), workspaces-app@sha256:aeb05e88…, agent image **v22** · MinIO bucket `agents-memory` (auto-created) · browser run as the test member `claude@splittingatom.com` in `foundry-demo`, Playwright 1.61 against https://foundry.atom.splittingatom.io plus ssh for PV checks.

Spec: `apps/workspaces/e2e/agents-memory.spec.ts` (`CATALYST_E2E_EMAIL/PASSWORD`, `GATE3_SSH`). Final run on the shipped build:

```
  ✓  1 e2e/agents-memory.spec.ts:77:5 › ac-1: remember prompts under ask-on-write and persists on allow (42.1s)
  ✓  2 e2e/agents-memory.spec.ts:107:5 › ac-2: a UI edit of MEMORY.md is visible to the agent on the next wake (22.0s)
  ✓  3 e2e/agents-memory.spec.ts:127:5 › ac-3: the 200-line index cap is enforced with a clear error (UI and API) (2.3s)
  3 passed (1.1m)
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 Agent `remember` call prompts (ask-on-write) and persists on allow | PASS | after a hibernate + fresh session the agent called the `remember` driver tool (annotated non-read-only, so the D9 pipeline raised an approval card naming `remember` — `memory/memory-ac1-prompt.png`); on **Allow** the adapter lifted the note into a `memory` event, compute appended `- [Memory probe <tag>](topics/project-memory-probe-<tag>.md) — …` to the index and wrote the typed topic file (both rows `updated_by=agent`), pushed the tree to the pod and the thread showed *Remembered 'Memory probe <tag>' in topics/…* (`memory/memory-ac1-remembered.png`); `GET /agents/memory` returned both files and `find /home/workspace/.pi/memory` on the pod listed the topic with the index containing the title |
| ac-2 User edit in the UI is visible to the agent on the next wake | PASS | `/agents/memory` editor: appended a secret-phrase line to `MEMORY.md`, **Save** (toast *Saved MEMORY.md vN*, `memory/memory-ac2-edited.png`); pod hibernated; the next session's wake materialized the index to the PV and the adapter appended it to the Pi system prompt, and the agent answered the phrase question with `PHRASE-<tag>` (`memory/memory-ac2-recalled.png`); the pod's `MEMORY.md` contains the line |
| ac-3 Index cap enforced with a clear error | PASS | editor with 201 lines shows `201 / 200 lines` and the cap warning before saving; **Save** surfaces the server's 422 *MEMORY.md has 201 lines; the index is capped at 200 lines — move detail into a topic file…* (`memory/memory-ac3-cap.png`); the same PUT via the API returns 422 with that detail and 200 lines save fine; the `remember` path refuses with the same message when the index is full (unit test) |

Unit/build: pytest 2790 (core memory rules incl. the cap + remember transformation, routes incl. tenancy + cap 422 + remember_note, relay: memory event → rows + MinIO + pod push + notice, invalid note → notice, wake ships memory; materializer), adapter 137 (memory payload validation, manifest-driven tree with prune that leaves foreign files, `POST /memory`, remember lift, index appended to the system prompt), Pi extension `node --test` 1, BFF proxy tests, vitest 89, `tsc` + `next build` clean.

Review (code-reviewer): no CRITICAL; the two HIGH (a storage blip could prune the PV copy; unversioned read-modify-write on the index) and the MEDIUM items were fixed in 2bf2277 before this run — strict record load with "leave the PV alone" on failure, version-checked writes (409) with retry for `remember`, splitlines-based cap on every path including the agent-writable PV copy (line-aware truncation in the prompt), control-character-free titles with escaped index links, file-count cap, hashed slugs for non-Latin titles, symlink containment in the pod, honest tool wording, memory marked as untrusted data in the prompt. Residual: `remember` under an `auto` allow-rule bypasses the approval card (as any allow-listed tool does); the reviewer notes a persisted-injection surface bounded to the 80-char index hook plus the title.

Design notes: layer 1 (Pi auto-compaction) and layer 2 (D4 history + search) were already live; this ticket is layer 4. The index is the only part that enters the prompt (bounded to 64 KB); topic files are read on demand with the read tool. A `remember` for an existing title extends the topic file with a dated section and leaves the index line as is. Vector layers stay deferred (the gateway `embed` alias is dark).
