# Artifact panel evidence — ticket 6a7a0021

Date: 2026-10-01 · commits ab8a474 / c3a2bba / 85ad49b · api@sha256:4ec3f0e8…, workspaces-bff@sha256:fb3fb412…, workspaces-app (digest-pinned), agent image v14 (Pi extension `catalyst-artifacts.ts`) · browser run as member claude@ on pod 3dc2bf53 (woken on v14) with Playwright 1.61 against https://foundry.atom.splittingatom.io

Spec: `apps/workspaces/e2e/agents-artifacts.spec.ts`. First full run: ac-1 and ac-3 passed, ac-2 hit a one-off 60 s stall on the page's initial agent lookup right after the previous test (BFF logged the lookup as 200); ac-2 alone then passed (7 s) and the whole spec passed again sequentially:

```
  ✓  1 e2e/agents-artifacts.spec.ts:41:5 › ac-1: an HTML chart renders in the sandboxed panel and cannot reach the parent origin (13.0s)
  ✓  2 e2e/agents-artifacts.spec.ts:66:5 › ac-2: an artifact from an earlier session reopens from history (body served from the record / MinIO) (6.8s)
  ✓  3 e2e/agents-artifacts.spec.ts:86:5 › ac-3: a code artifact is highlighted and offers copy/download (4.4s)
  3 passed (24.7s)
```

Record and store after the first run (compute1, app DB + MinIO from inside the api pod):
```
--- artifact rows (last 30m): kind | title | bytes | blob_ref
html|Namespace chart|1993|agents-artifacts/500e9a8a-…/7e1ae7c0-….html
code|Top namespaces|114|agents-artifacts/09a76924-…/fcf53827-….txt
--- MinIO objects in agents-artifacts: key size content-type
09a76924-…/fcf53827-….txt 114 text/plain; charset=utf-8
500e9a8a-…/7e1ae7c0-….html 1993 text/html; charset=utf-8
```

| Criterion | Result | Evidence |
|---|---|---|
| ac-1 An HTML chart renders in the right panel and cannot access the parent origin | PASS | the agent called `create_artifact(kind=html)`; the chip appeared in the thread and the panel rendered the page (inline script ran, "CHART-OK" visible) inside `<iframe sandbox="allow-scripts allow-forms" srcdoc>`; an in-frame probe found `window.parent.document` → `SecurityError`, `document.cookie` → `SecurityError`, `window.origin === "null"`, and the first head child is our CSP meta (`default-src 'none' … connect-src 'none'`) — `artifacts/artifacts-ac1-chart.png` |
| ac-2 Artifact persists in MinIO and reopens from history | PASS | a markdown artifact from one session reopened after navigating away and back: the panel listed it from `GET …/artifacts`, the body came from the record/MinIO through the message blob route (served `text/plain; nosniff`), and the chip in the replayed thread opened it — `artifacts/artifacts-ac2-reopened.png`; the MinIO listing above shows bodies stored under `<session>/<message>.<ext>` with their media type and rows carrying only the reference |
| ac-3 Code artifacts show syntax highlighting with copy/download | PASS | a `kind=code, language=sql` artifact rendered with keyword/comment tokens (`data-token`), Copy put the SQL on the clipboard ("Copied"), Download offers `top-namespaces.sql` as a `data:text/plain` URL — `artifacts/artifacts-ac3-code.png` |

Unit/build: root 2681, BFF 111, adapter 115 (artifact lifting + validation), Pi extension `node --test` 2, vitest 60 (reducer/model/view/panel incl. CSP-first wrapper and bypass attempts), `tsc` + `next build` clean.

Security review (code-reviewer): the first cut spliced the CSP meta into the artifact's own `<head>` (bypassable by a comment/early script/look-alike tag) — fixed in 85ad49b by always emitting our wrapper document with the CSP first and stripping content-supplied CSP/refresh/base metas; artifacts are validated in the adapter and again in compute (kind, title, size recomputed, 2 MB cap), the inline fallback is bounded, artifact rows are never JSON-offloaded, the artifact bucket has its own retention setting, listing filters in SQL and no longer exposes `blob_ref`. Residual risk (documented): CSP cannot block in-frame self-navigation; the sandbox grants no popups or top navigation. Note: MinIO reported no lifecycle rule on the new bucket (the best-effort `put_bucket_lifecycle_configuration` is logged, not fatal) — artifacts currently never expire, which satisfies "persists".
