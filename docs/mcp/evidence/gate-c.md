# Gate C evidence: Explorer in Claude (CAT-232)

Date: 2026-10-18. All proofs ran against the **deployed internal-only** `mcp`:

- Deployment `mcp`, 2 replicas, `localhost:30500/catalyst/mcp@sha256:d0362507…`, git `e23c0af`.
- Reached through an ssh tunnel to `kubectl port-forward svc/mcp` on `127.0.0.1:18819`.
- Upstream: the live API, with real `POST /auth/introspect`.
- Credential: the personal key `mcp-go-gate-a` (claude@). It never appears in any log or file here.
- The ingress is untouched; the public `/mcp` is still the Python server.

**Owner decisions (ask-point, 2026-10-18).** Exposure is the port-forward plus a local stdio bridge, so the cluster serves nothing new. The agent added a temporary `catalyst-go` entry to the owner's `claude_desktop_config.json`, using the claude@ gate key. The original was backed up first, and the entry was removed after the gate.

**Owner sign-off (2026-10-18):** "Gate C confirmed, move to phase D"

Phase C tickets: CAT-228 (discovery tools), CAT-229 (`preview_table`), CAT-230 (`open_lakehouse_explorer` + `ui://` resource), CAT-231 (the Lakehouse Explorer app). Evidence: `cat-228.md` … `cat-231.md`.

| # | Proof | Result |
|---|---|---|
| 1 | Claude Desktop connector; asking it to open the explorer renders the app | **PASS**: rendered in a regular Desktop chat, confirmed by the owner. Desktop's `claude-ai` client called `open_lakehouse_explorer`, then `resources/read ui://catalyst/lakehouse-explorer` |
| 2 | ext-apps `basic-host` renders it | **PASS**: light, dark and 440 px narrow screenshots |
| 3 | Expanding a namespace makes exactly one tool call (server log) | **PASS**: one `list_namespace_tables` per expansion in the pod request log, none on re-expand (basic-host and Desktop) |
| 4 | A table shows its schema and a 50-row preview | **PASS**: `describe_table` + `preview_table` on selecting `mlb.lahman.batting`; schema + grid shown |
| 5 | `Use in chat` produces the message in Claude | **PASS**: confirmed by the owner in Desktop; basic-host received exactly ``Use table `mlb.lahman.batting` `` |
| 6 | A model turn after selecting a table shows the model got the context | **PASS**: confirmed by the owner in Desktop (asked which table was selected); basic-host received the documented context update |
| 7 | `resources/read` contentHash equals the CI artifact hash | **PASS**: `393ed493…` in three places (below) |

## 1, 5, 6: Claude Desktop (2.42304.0)

**Bridge.** The `catalyst-go` entry runs `mcp-remote` 0.14.3, pinned and installed locally, against `http://127.0.0.1:18819/mcp`. The key arrives through an `${AUTH_HEADER}` env substitution, and the bridge logs only the header name. Desktop's initialize advertises `extensions: {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}`, and the bridge passes the server's extension capability, `_meta.ui` and the resource through unchanged.

**Agent mode doesn't render apps.** Desktop opens two connections per server: `claude-ai` (regular chat) and `local-agent-mode-<server>`. The first attempt ran in an agent-mode session. That client called `open_lakehouse_explorer` but never read the `ui://` resource, so it showed only the tool's text fallback ("18 catalogs, 35 namespaces. Expand a catalog …"), which is what the fallback is for. In a **regular chat**, the `claude-ai` client rendered the app. Worth knowing for user docs: MCP Apps render in regular Desktop chats, not in local agent mode.

Desktop's bridge log (`gate-c/gate-c-desktop-bridge-log.txt`, the regular-chat connection):

```
[69852] [Local→Remote] initialize            "claude-ai (via mcp-remote 0.14.3)"
[69852] [Local→Remote] tools/list
[69852] [Local→Remote] resources/list
[69852] [Local→Remote] tools/call            open_lakehouse_explorer
[69852] [Local→Remote] resources/read        ui://catalyst/lakehouse-explorer
[69852] [Local→Remote] tools/call            list_catalog_namespaces
[69852] [Local→Remote] tools/call            list_namespace_tables
[69852] [Local→Remote] tools/call ×2         describe_table, preview_table
```

The same calls in the deployed pods' request log (`gate-c/gate-c-desktop-server-log.jsonl`), all as claude@ (`sub 6d306325…`):

```
23:16:55 resources/read                    ok
23:16:55 tools/call open_lakehouse_explorer ok  upstream 200
23:17:00 tools/call list_catalog_namespaces ok  (namespaces cache hit, no upstream call)
23:17:01 tools/call list_namespace_tables   ok  (last upstream 404 = views listing disabled → no views)
23:17:03 tools/call describe_table          ok  upstream 200
23:17:06 tools/call preview_table           ok  upstream 200
```

The owner then clicked **Use in chat** and asked Claude which table was selected. Both behaved as specified (owner confirmation above).

## 2, 3, 4: ext-apps basic-host against the deployed service

The harness is ext-apps v2.0.3 `examples/basic-host`, a CORS + Bearer shim, the tunnel, and Playwright headless Chromium. Tool calls were read from the **deployed pods'** request logs (`kubectl logs -l app.kubernetes.io/name=mcp`), not from a local binary. Records: `gate-c/gate-c-host-run.json` and `gate-c/gate-c-server-log.jsonl`.

| Step | Pod-logged `tools/call`s (light and dark identical) |
|---|---|
| Render from tool result | `open_lakehouse_explorer` ×2, both issued by the host (React StrictMode double effect in basic-host's dev build); the app makes none |
| Expand catalog `mlb` | `list_catalog_namespaces` |
| Expand namespace `lahman` | `list_namespace_tables` |
| Collapse and re-expand `lahman` | none |
| Select `batting` | `describe_table`, `preview_table` |

The host log recorded one `ui/update-model-context`:

```
{catalog:"mlb", namespace:"lahman", name:"batting", kind:"table",
 identifier:"mlb.lahman.batting", columns:[22 × {name,type,nullable}]}
+ "The user selected the table mlb.lahman.batting (22 columns) in the Lakehouse Explorer."
```

**Use in chat** produced `{"role":"user","content":[{"type":"text","text":"Use table `mlb.lahman.batting`"}]}`.

Screenshots: `gate-c/gate-c-basic-host-light.png`, `-dark.png`, `-light-rows.png`, `-dark-rows.png` (the 50-row grid), and `-narrow.png` (440 px, stacked).

## 7: Hash equality

| Source | sha256 |
|---|---|
| Committed CI artifact `mcp/internal/app/dist/lakehouse-explorer.html.sha256` (git `e23c0af`) | `393ed493425f4aa2080049a89306454fcd2d4d538d17b869952a0eec39ce74b0` |
| Clean rebuilds: fresh worktree on macOS node 25, and `node:22-bookworm-slim` on Linux, as CI runs it | `393ed493425f4aa2080049a89306454fcd2d4d538d17b869952a0eec39ce74b0` |
| Deployed `resources/read ui://catalyst/lakehouse-explorer`: sha256 of the returned text (264,534 bytes) | `393ed493425f4aa2080049a89306454fcd2d4d538d17b869952a0eec39ce74b0` |
| Deployed `_meta["io.splittingatom/contentHash"]` in the same response | `393ed493425f4aa2080049a89306454fcd2d4d538d17b869952a0eec39ce74b0` |

GitHub Actions is billing-blocked, so "CI artifact" here means the committed artifact that the CI job's rebuild must reproduce byte for byte. The same steps were run locally and in the Linux container.

## Clean-up after the gate

- Removed the `catalyst-go` entry from `claude_desktop_config.json`; the other settings are unchanged.
- Closed the tunnel and stopped the remote port-forward.
- The local bridge install lived in the session scratchpad.
