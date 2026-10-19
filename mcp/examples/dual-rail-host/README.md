# Dual-rail sample host

A minimal MCP Apps host that shows the two Catalyst apps working together:
the **Lakehouse Picker** in the left rail, **Lake Query** in the middle, and a
stand-in chat composer on the right. It implements the routing rule agreed for
CAT-241/242 (the same rule Kobe implements in KOBE-432):

- a picker click sends `` `catalog.namespace.table` `` as a `ui/message`;
- Lake Query publishes its editor SQL through `ui/update-model-context`;
- while routing is on and Lake Query is open, the host appends the bare
  identifier to that SQL and re-sends it to Lake Query as a `tool-input`;
  otherwise the click lands in the composer. "Send to chat" from Lake Query
  always lands in the composer.

```bash
cd mcp/examples/dual-rail-host
npm install
npm run build
MCP_KEY=pk_live_… MCP_URL=https://catalyst-api.atom.splittingatom.io/mcp npm run serve
# open http://localhost:8090/
```

`serve.mjs` keeps the key server-side (the browser talks to `/mcp` on the same
origin) and serves the sandbox proxy on the next port so each app runs in a
separate origin, the way the ext-apps `basic-host` does. `MCP_URL` defaults to
a local `catalyst-mcp` on :8819. The MCP server must serve `open_lakehouse_picker`
and `open_lake_query` (branch `feat/mcp-apps-picker-query` or later).

This is a sample, not a product surface: no auth UI, no persistence, one user.
