# Skills (D6) evidence — ticket 6c6717c5

Date: 2026-10-01 · commits 355c616 (review fixes) / ca2ecac / 7f01462 / 277c256 / f41a108 / a8c81e7 / 96d04c3 · api@sha256:fe313a29… (api + scheduler-worker + compute, digest-pinned), workspaces-app@sha256:deca7dd1…, bff@sha256:7de460a1…, agent image **v18** · browser run as the test member `claude@splittingatom.com` in `foundry-demo` (pod 3dc2bf53 / ns catalyst-ws-a54d7c34ea), Playwright 1.61 against https://foundry.atom.splittingatom.io plus ssh for PV and process checks.

Spec: `apps/workspaces/e2e/agents-skills.spec.ts` (`CATALYST_E2E_EMAIL/PASSWORD`, `GATE3_SSH/POD_ID/NS`). Final run on the shipped build:

```
  ✓  1 e2e/agents-skills.spec.ts:119:5 › ac-1: an enabled catalog skill's script runs inside the pod (38.4s)
  ✓  2 e2e/agents-skills.spec.ts:134:5 › ac-2: a user who disabled the skill has no .pi/skills/<slug> after the next wake (59.4s)
  ✓  3 e2e/agents-skills.spec.ts:148:5 › ac-3: an agent with skills_mode: exclusive loads only its own skills (1.1m)
  3 passed (2.8m)
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 A skill with a script executes inside the pod when enabled | PASS | `/agents/skills` lists the catalog skill *Lake recipes* (`catalog · v1`, `SKILL.md · scripts/lake_hello.sh`); the member switched **Enable Lake recipes** on (toast *Lake recipes enabled for you*, `enabled_skills` = the version id at the user-global level); the pod was hibernated and a new session woke it (materializer reason `wake`, `skills_written=1`); asked to use the skill, Pi read `/home/workspace/.pi/skills/lake-recipes/SKILL.md` unprompted (read-only built-in) and called `bash …/scripts/lake_hello.sh`, which asked once (ask-on-write); after **Allow** the reply quoted `LAKE-SKILL-OK`; `ls /home/workspace/.pi/skills` on the PV shows `lake-recipes` — `skills/skills-ac1-script-ran.png` |
| ac-2 A user who disabled the skill has no `/.pi/skills/<slug>` on wake | PASS | the toggle switched off (toast *Lake recipes disabled for you*), pod hibernated, next session woke it and the agent answered `ready`; `ls /home/workspace/.pi/skills` no longer contains `lake-recipes` (manifest-driven prune) — `skills/skills-ac2-disabled.png` |
| ac-3 Agent with `skills_mode: exclusive` loads only its own skills | PASS | the member created a personal skill *Noise \<tag\>* in the editor and enabled it, then created agent *Exclusive \<tag\>* with `skills: lake-recipes` + *Only these skills* (`skills_mode: exclusive`); after hibernation, **Use** opened a pinned session and the agent identified itself as `EXCLUSIVE-<tag> READY`; the PV holds both bundles (enabled ∪ declared), but Pi registered only the declared one: the session's system prompt (`<available_skills>` in the newest `.pi/sessions/*.jsonl`) lists `/home/workspace/.pi/skills/lake-recipes/SKILL.md` and no `noise-<tag>` (the adapter spawned Pi with `--no-skills --skill …/lake-recipes`; argv itself is not observable because Pi retitles its process) — `skills/skills-ac3-exclusive.png` |

Unit/build: pytest 2703 (bundle validation/pack/unpack, effective-set rule, skills routes incl. author/admin-only edits + catalog-slug protection + 409 on version conflict, repository uuid[] casts, materializer skills payload, session spec `skills`), adapter tests (skills materialize/prune, `--no-skills`/`--skill` spawn args), Pi extension `node --test` 7 (policy incl. built-in hints), vitest 79, `tsc` + `next build` clean.

## Defects the E2E found (all fixed in this ticket)

1. **Settings write 500** — `enabled_skills`/`enabled_connections` are `uuid[]`; psycopg2 adapts a Python list to `text[]` (INSERT rejected) and has no uuid-array typecaster (RETURNING came back as the string `{…}` and failed model validation). Repository now casts `%s::uuid[]` on write and reads `::text[] AS …` (277c256, f41a108; repository tests pin both).
2. **ask-on-write prompted for `read`** — Pi's built-in tools carry no MCP annotations, so every built-in was rated destructive/open-world and `read` asked for approval. `BUILTIN_HINTS` in `catalyst-policy.ts` rates read/grep/find/ls read-only and bash/powershell/write/edit as writes; explicit MCP hints still win; unknown tools stay risky (a8c81e7, agent image v18). This also affects the approvals ticket's "read-only tools run unprompted" behaviour for built-ins (MCP tools were already correct).
3. **Toggle UX** — the enable checkbox only flipped after the write + reload; it now flips optimistically and reverts on failure (7f01462).

Review fixes earlier in the ticket (code-reviewer + security review of 355c616): failed uploads delete their index row (clean retries); only the author, a workspace admin or a super-admin can version/deprecate a workspace skill; catalog slugs cannot be shadowed by personal/workspace skills; the UI treats a skill family as enabled when any version id is listed (`family_ids`); the bundle cache is byte-bounded; a session whose agent declares a skill missing from the PV re-materializes (reason `skills`) before its turn.

Residual notes: Pi sets `process.title`, so `ps`/`/proc/<pid>/cmdline` show only `pi` — registration evidence comes from the session file's `<available_skills>` section; a repo-sourced skill removed from the repo is not auto-deprecated (sync only adds/updates); two tabs toggling at once are protected only by a re-read before write.
