# testdata

## python-tools-list.json

The M17 compatibility contract: `name`, `description` and `annotations` of the 18 tools the
Python `mcp_server/` serves, captured from the live server on 2026-10-18 (the deployed
`mcp_server/server.py` was md5-identical to `main@32b6db7`). `internal/tools/frozen_test.go`
diffs the Go `tools/list` against it; `internal/tools/descriptions.go` was generated from it.

Capture command (the Python `/mcp` is unauthenticated until CAT-234):

```bash
curl -s https://catalyst-api.atom.splittingatom.io/mcp/ \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H 'Mcp-Protocol-Version: 2025-11-25' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \
  | sed -n 's/^data: //p' \
  | jq '[.result.tools[] | {name, description, annotations}] | sort_by(.name)'
```

Do not edit the file to make a test pass: a change here is a change to what every
connected client has consented to (Foundry re-consent, Kobe re-pin).
