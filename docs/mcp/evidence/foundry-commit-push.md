# Foundry portal Commit on MCP-created Runtimes: push 403 fixed

Date: 2026-11-08 · Ticket: WS c234101b · Reported on `showcase-flask-hello--hello` (24e6d658, owner chris@, created via Foundry MCP `create_runtime`)

## Symptom

The portal's Commit action (`POST /runtimes/{id}/commit`) ran `git commit && git push -q origin HEAD` in the pod. The commit succeeded, the push answered `remote: Forbidden … 403`, the route returned 502 "git failed: …403". Each retry added one more local "checkpoint from Catalyst Foundry" commit; the Runtime held 5 of them.

## Causes

1. **Read-only remote credential.** Runtimes provisioned through the Foundry MCP are cloned with compute's clone token (`read:repository`, WS b4378503) and that token stays in `.git/config` as the origin credential (`oauth2:<token>@git.atom…`). Portal-provisioned Runtimes embed the user's managed PAT (`write:repository`), so they could push. Every MCP-created Runtime was push-less.
2. **Runtime artifacts in the commit.** `git add -A` staged the python-app venv (`.foundry-venv`, 1,183 files, ~202k lines) and the pod's `.gitconfig`; nothing ignored them.

## Fix (compute, digest-pinned; `services/compute/runtimes.py`, `services/compute/push_token.py`, `core/compute/forgejo_authz.py`)

- `_commit_runtime` mints a **per-commit `write:repository` token** for the caller's own shadow user (`catalyst-push-<stamp>-<rand>`), pushes with `https://oauth2:<token>@<origin-without-credentials>` `HEAD:refs/heads/<branch>` on the command line only, then revokes the token. `.git/config` is never touched; Forgejo still enforces the user's real repository permission. Without admin basic credentials it falls back to `git push origin` as before. Leftover push tokens are pruned with the clone tokens (24 h).
- Before staging, `.git/info/exclude` gets `.foundry-venv/ .packages/ .gitconfig node_modules/ .npm/` (local; untracked files only). `foundry-app-run` (python-app, node-app) writes the same excludes at start (images to be rebuilt on the next runtime refresh).
- Clear outcomes: push 403 → **HTTP 403** "commit <sha> is saved in the Runtime but the Git host refused the push: your account cannot write to this Project"; other push errors → 502 with git's message; detached working copy (deployed by sha / rolled back) → **409** "deploy a branch such as main before committing"; after a successful push `origin/<branch>` is updated so the portal badge does not show the commit as unpushed.
- Tests: `tests/unit/test_runtime_commit_push.py` (9), `tests/unit/test_push_token.py` (6); the generated script was also run against a local bare repo (excludes honoured, push, idempotent, detached detection).

## Live verification

| Check | Runtime | Result |
|-------|---------|--------|
| Commit route on the reported Runtime as admin (nothing pending) | showcase-flask-hello--hello | 200 `nothing to commit`; compute log: mint `POST /users/admin-cat/tokens` 201 → `DELETE …/tokens/121` 204 |
| Commit while detached (after rollback by sha) | mcp-e2e-08002225 / pyapp (claude@) | 409 with branch guidance |
| Deploy main, edit README in the pod, Commit | same | `{"committed":true,"commit_sha":"b750433"}`; Forgejo HEAD b750433 by claude; tree = README.md, app.py, requirements.txt (no venv) |
| Tracking ref after push | same | first build: pod `ahead 1` → fixed with `git update-ref`; final build (compute `api@sha256:732545e82866…`): second commit 6147ac1 pushed, pod `## main...origin/main` (in sync), Forgejo HEAD 6147ac1 |

## Cleanup of the reported Runtime

The 5 pending commits contained only `.foundry-venv` and `.gitconfig` (no application changes), so they were soft-reset to `origin/main` (c150b2e) instead of pushed; excludes added; working tree clean.
