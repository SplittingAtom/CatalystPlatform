# Dockerfiles

Two new Dockerfiles were created for the k3s migration. The existing Dockerfiles for shield, flight-rust, and terminal were reused with minor fixes.

## New: API Dockerfile (`Dockerfile` at project root)

Multi-stage Python 3.11 build. Shared by both the `api` deployment and `scheduler-worker` deployment (different entrypoint command).

```
Builder stage: python:3.11-slim-bookworm
  - Installs gcc, libpq-dev for building psycopg2
  - pip install requirements.txt + email-validator, cryptography, websockets, numpy, pandas

Runtime stage: python:3.11-slim-bookworm
  - Runtime deps: curl, libpq5
  - Copies api/, core/, config/, models/, reactor/ directories
  - Non-root user: catalyst (uid 1000)
  - DuckDB temp dir at /mnt/duckdb-spillover
  - POLARS_RTCOMPAT=1 required for CPU compatibility
  - Entrypoint: uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2
  - Health check: curl http://localhost:8000/health
```

**Extra packages beyond requirements.txt:** The following packages are imported by the codebase but were not listed in `requirements.txt`:
- `email-validator` — required by Pydantic for email fields
- `cryptography` — used by `core/catalog_backup.py` (Fernet encryption)
- `websockets` — used by the terminal proxy
- `numpy` — used by data processing code
- `pandas` — available for scheduler script jobs

## New: UI Dockerfile (`ui/Dockerfile`)

Multi-stage Node 22-alpine build with Next.js standalone output.

```
deps stage: node:22-alpine
  - npm ci at the REPO ROOT (monorepo workspaces: ui, packages/tokens, packages/ui)

builder stage: node:22-alpine
  - NEXT_PUBLIC_* build args (baked into client bundle)
  - npm run build --workspace ui (produces ui/.next/standalone rooted at the repo)

runner stage: node:22-alpine
  - Non-root user: nextjs (uid 1001)
  - Copies ui/.next/standalone, ui/.next/static, ui/public
  - Entrypoint: node ui/server.js
  - Health check: wget http://localhost:3000/
```

**Build context is the repo root** (`docker build -f ui/Dockerfile .`), so the
build can see `packages/*` workspace dependencies. `ui/Dockerfile.dockerignore`
(BuildKit per-Dockerfile ignore) allowlists only the workspace manifests,
`ui/`, and `packages/`.

**Critical:** `NEXT_PUBLIC_*` env vars must be passed as `--build-arg` during `docker build`. They are compiled into the JavaScript bundle and cannot be changed at runtime.

### Required Build Args

| Arg | Value |
|-----|-------|
| NEXT_PUBLIC_API_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_RUST_API_URL | https://catalyst-flight.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_URL | https://catalyst-api.atom.splittingatom.io |
| NEXT_PUBLIC_SUPABASE_ANON_KEY | (from secrets) |

**Note:** `NEXT_PUBLIC_SUPABASE_URL` points to the API domain (not GoTrue directly) because the Supabase client in `ui/src/lib/supabase/client.ts` proxies all auth requests through the Python API to avoid CORS issues.

## Modified: next.config.ts

Added `output: "standalone"` and `export const dynamic = "force-dynamic"` to `layout.tsx` to prevent Next.js from trying to prerender pages during build (pages are all client-side and need the API at runtime).

## Modified: shield/Dockerfile

Updated Go version from `golang:1.22-alpine` to `golang:1.24-alpine` to match `go.mod` requirement (`go 1.24.0`).

## Existing: rust-flight/Dockerfile

Used as-is. Multi-stage Rust nightly build with `debian:bookworm-slim` runtime.

## Existing: docker/terminal/Dockerfile

Used as-is. Debian bookworm-slim with Node.js 22, ttyd, and Claude CLI.

## .dockerignore Files

Two `.dockerignore` files were created:

**Root `.dockerignore`** — excludes ui/, rust-flight/, shield/, docker/, docs/, tests/, node_modules, .git, .env files

**`ui/.dockerignore`** — excludes node_modules, .next, .env.local, coverage, .git
