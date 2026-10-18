# catalyst-mcp

The Catalyst MCP server: a thin, stateless proxy over the Catalyst REST API, built on
[`modelcontextprotocol/go-sdk`](https://github.com/modelcontextprotocol/go-sdk).
It serves MCP 2026-07-28 (stateless) and the 2025-11-25 / 2025-06-18 handshake.
Spec: [`docs/mcp/SPEC.md`](../docs/mcp/SPEC.md).

## Run locally

```bash
cd mcp
MCP_PROXY_BASE_URL=http://localhost:8000 go run ./cmd/catalyst-mcp
# MCP endpoint: http://localhost:8819/mcp   health: /healthz   readiness: /readyz
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `MCP_PROXY_BASE_URL` | `http://api:8000` | REST API every tool proxies to |
| `MCP_PROXY_TIMEOUT_SECONDS` | `120` | upstream request timeout |
| `MCP_ALLOWED_HOSTS` | *(unset)* | comma-separated; when set, `/mcp` rejects other `Host` values with 421 |
| `MCP_HOST` / `MCP_PORT` | `0.0.0.0` / `8819` | listen address |

## Checks (the `mcp` CI job)

```bash
go vet ./... && go test -race ./... && go run golang.org/x/vuln/cmd/govulncheck@v1.9.0 ./...
docker build -t catalyst-mcp ./   # distroless, runs as nonroot
```
