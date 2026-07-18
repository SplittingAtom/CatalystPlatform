# services/workspaces — Workspaces BFF

FastAPI backend-for-frontend: **the only path between the Workspaces app and
Forgejo**. It owns the Forgejo admin token and impersonates the Catalyst user
on every request via the `Sudo` header (pattern validated in
`spike/FINDINGS.md`), so Forgejo remains the permission-enforcement point
while never being exposed to users.

## Surface

| Route | What |
|-------|------|
| `GET /workspaces` | Orgs the user belongs to (Workspace = Forgejo org) |
| `GET /workspaces/{org}/projects` | Repos in an org (Project = repo) |
| `GET /projects/{o}/{r}/tree?ref=` | Repo tree at ref (SHA-cached) |
| `GET /projects/{o}/{r}/readme?ref=` | README at ref (SHA-cached) |
| `GET /projects/{o}/{r}/raw/{path}?ref=` | Raw file bytes |
| `GET /projects/{o}/{r}/commits` | Commit list |
| `GET /projects/{o}/{r}/commits/{sha}/diff` | Commit diff (text) |
| `POST /webhooks/forgejo` | Forgejo webhook receiver (HMAC verified) → `events:forge` |
| `GET /events/stream` | SSE out of `events:forge` (`?from_start=1`, `?once=1`) |
| `GET /healthz` | Public health + cache stats |

All user routes require a Catalyst (GoTrue) JWT — HS256 with
`SUPABASE_JWT_SECRET`, same validation as the main API. The Forgejo username
is derived from the JWT email localpart (interim rule until the identity
ticket lands the authoritative mapping).

## Event bridge

Forgejo webhooks (HMAC `X-Forgejo-Signature`, secret `FORGE_WEBHOOK_SECRET`)
are published to the `events:forge` Valkey stream and re-emitted to portal
clients over SSE.

## Caching

Tree and README responses are cached by resolved **commit SHA** (immutable →
no TTL, size-bounded LRU). Ref resolution itself always hits Forgejo, so
permissions are enforced on every request even on cache hits.

## Config (env)

`FORGEJO_URL`, `FORGEJO_ADMIN_TOKEN` (secret `workspaces-bff-secrets`),
`SUPABASE_JWT_SECRET` (from `catalyst-secrets`), `FORGE_WEBHOOK_SECRET`,
`VALKEY_URL`. Deployment: `k8s/system/workspaces-bff.yaml`, image built from
`services/workspaces/` (`make -C k8s build-bff`).

## Dev

```bash
pip install -r requirements-dev.txt
pytest         # 16 tests, fully faked Forgejo + stream
```
