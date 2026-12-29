# Catalyst Platform — API Integration Guide

> Hand this file (and the `catalyst-openapi.json` next to it) to any external project — e.g. a VS Code extension — that needs to talk to the Catalyst Platform backend. It is self-contained: you do **not** need access to the Catalyst source repo to use it.

Catalyst is a self-service AI datalake for Apache Iceberg tables on S3. The backend is a **FastAPI** application (the "control plane"), with a separate **Rust Arrow Flight** server for high-performance data queries (the "data plane"). For almost everything an extension needs — auth, catalog browsing, SQL queries, ingestion — you talk to the Python API.

---

## 1. Base URLs

| Environment | Python API (control plane) | Rust data plane (HTTP) |
|-------------|----------------------------|------------------------|
| **Production** | `https://catalyst-api.atom.splittingatom.io` | `https://catalyst-flight.atom.splittingatom.io` |
| **Local dev** | `http://localhost:8000` | `http://localhost:8817` |

Make the base URL a **user-configurable setting** in the extension (e.g. `catalyst.apiUrl`). Default it to the production URL. The Rust base URL is only needed if you stream large query results via DataFusion; the Python API covers the rest.

Interactive references served by the live API:
- `GET /openapi.json` — full machine-readable spec (snapshot provided alongside this guide)
- `/docs` — Swagger UI
- `/redoc` — ReDoc

---

## 2. Generate a typed client from the OpenAPI spec

The spec (`catalyst-openapi.json`, 416 paths) is the source of truth for request/response shapes. Generate a typed TypeScript client instead of hand-writing calls:

```bash
# Lightweight: just types
npx openapi-typescript catalyst-openapi.json -o src/catalyst-api.d.ts

# Full client (types + fetch functions)
npx @hey-api/openapi-ts -i catalyst-openapi.json -o src/client
```

Refresh the snapshot any time the API changes:

```bash
curl -s https://catalyst-api.atom.splittingatom.io/openapi.json -o catalyst-openapi.json
```

> ⚠️ **Note on auth in the spec:** The OpenAPI document does **not** declare `securitySchemes` (auth is enforced by server middleware, not per-route FastAPI dependencies). So the generated client won't add auth headers for you — you must inject them yourself. See §3.

---

## 3. Authentication

Auth is gated globally by the **`auth_enabled`** feature flag, which is **disabled by default**. Your extension must handle both states:

- **Auth disabled** → no credentials needed; calls succeed anonymously.
- **Auth enabled** → every non-public call needs a credential header.

Best practice: probe `GET /auth/status` on startup (it's public) to learn whether auth is on, then prompt for a credential only if needed.

### 3.1 Credential types

| Type | Header | Token shape | Best for |
|------|--------|-------------|----------|
| **Personal API key** | `X-API-Key: pk_live_…` | `pk_live_…` | **← Recommended for an extension.** Self-service, user-generated, 1–30 day expiry. |
| **Service account key** | `X-API-Key: sk_live_…` | `sk_live_…` | Shared/system integrations. |
| **User JWT** | `Authorization: Bearer <jwt>` | Supabase GoTrue JWT | Full interactive login flow (heavier — needs token refresh). |

> **API keys may use either header.** `X-API-Key: pk_live_…` is preferred. `Authorization: Bearer pk_live_…`/`sk_live_…` has also been accepted since `c4775c8`, for MCP clients that can only send a bearer token (`extract_api_key` in `api/middleware/auth.py`). JWTs never carry these prefixes, so there is no ambiguity.

**Recommendation:** Use **personal API keys**. A user creates one in the Catalyst UI (My Settings → API Keys) and pastes it into the extension settings (store it with VS Code `SecretStorage`, never in plain settings). Send it as:

```http
X-API-Key: pk_live_xxxxxxxxxxxx
```

### 3.2 Public endpoints (no auth, even when `auth_enabled` is on)

- `GET /health`
- `GET /info`
- `GET /auth/status`
- `POST /auth/introspect` (it authenticates the caller itself; see §3.3)
- `GET /docs`, `/redoc`, `/openapi.json`
- `GET /metrics`

Additionally, when auth is enabled, individual modules can be configured for public access via endpoint-security policies — so a 401 is module-specific, not global.

### 3.3 Validating credentials from another component: token introspection

To check whether a credential is valid and find out who it belongs to and what they may do, from any language, call **`POST /auth/introspect`**. Don't decode JWTs or hash API keys yourself. It accepts a JWT, `sk_live_` or `pk_live_` key in either header form or as an RFC 7662 `token` parameter. It returns the principal (`sub`, `principal_type`, `email`), `is_super_admin`, groups, effective permissions and the granted `module:action` scope, or exactly `{"active": false}`.

**Full versioned contract:** [`auth-introspection.md`](auth-introspection.md) (contract version 1). It covers request and response shapes, the caller policy, error semantics, rate limits, and cache guidance. Revocation latency equals your cache TTL plus the server's 30 s.

### 3.4 Looking people and groups up from a server: the service directory

To ask whether a person is still active and which groups they are in when they are not signed in, or to search people and groups by name, a **service account** with the `directory:read` permission calls **`GET /auth/directory/*`**.

**Full versioned contract:** [`service-directory.md`](service-directory.md) (contract version 1), with the operator's setup steps.

### 3.5 Minimal client (reference)

```ts
const API_BASE = config.get("catalyst.apiUrl") ?? "https://catalyst-api.atom.splittingatom.io";

async function callCatalyst<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await secrets.get("catalyst.apiKey"); // VS Code SecretStorage
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string>),
  };
  // API keys go in X-API-Key; only JWTs use Authorization: Bearer.
  if (token?.startsWith("pk_live_") || token?.startsWith("sk_live_")) {
    headers["X-API-Key"] = token;
  } else if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`Catalyst ${res.status}: ${body || res.statusText}`);
  }
  return res.json() as Promise<T>;
}
```

If you use JWTs instead of API keys, also handle a `401` by refreshing the token once and retrying (the Catalyst UI does exactly this). API keys don't need refresh — they're valid until expiry.

---

## 4. Data model (so endpoint paths make sense)

Catalyst follows Apache Iceberg's hierarchy:

```
Catalog → Namespace → Table → Fields
```

- **Catalog** — top-level grouping (e.g. `baseball`, `sales`).
- **Namespace** — domain grouping with a storage **tier** (`Bronze`/`Silver`/`Gold`/`Sandbox`). Naming convention: `_raw` = Bronze, `_cleaned` = Silver, no suffix = Gold.
- **Table** — an Iceberg table.
- **View** — a saved SQL query.

**Identifiers:** `catalog.namespace.table` — e.g. `baseball.mlb_raw.batting`. Names are lowercase, start with a letter, `[a-z0-9_]` only.

**SQL uses the dotted identifier directly:**
```sql
SELECT * FROM baseball.mlb.batting LIMIT 10
```

---

## 5. Columnar response envelope

Data endpoints return columnar JSON (note: arrays-of-columns, **not** rows):

```json
{
  "schema": [{"name": "player_id", "type": "string"}, {"name": "year", "type": "long"}],
  "data": { "player_id": ["abc", "def"], "year": [2020, 2021] },
  "row_count": 2,
  "total_count": 5000
}
```

To turn this into row objects:

```ts
function toRows(r: { schema: {name:string}[]; data: Record<string, unknown[]>; row_count: number }) {
  return Array.from({ length: r.row_count }, (_, i) =>
    Object.fromEntries(r.schema.map(c => [c.name, r.data[c.name][i]]))
  );
}
```

---

## 6. Endpoint map

The API has 416 paths across ~40 route groups. The ones an extension is most likely to use:

| Group | Path prefix | What it does |
|-------|-------------|--------------|
| Health / info | `/health`, `/info`, `/auth/status` | Liveness, version, whether auth is on |
| Namespaces | `/namespaces` | List/create/delete namespaces |
| Tables | `/tables` | Create tables, schema, snapshots, rollback, delete |
| Data | `/data/...` | RESTful table reads with filter/sort/paginate |
| **Query** | `POST /query/sql` (or `/query`) | Run SQL (DuckDB). CTAS, history, export |
| Ingestion | `/ingestion` | Upload CSV/JSON/Parquet, bulk import, API ingestion, file preview |
| Storage | `/storage` | S3 bucket mgmt, file browser, bucket resolution |
| Views | `/views` | Saved SQL views (CRUD, versions, tags, stars) |
| Gists | `/gists` | Code snippets (saved queries are SQL gists) |
| Scheduler | `/scheduler` | Scheduled jobs and runs |
| Config | `/config/v2/...` | DB-backed config + feature flags |
| Auth/Users | `/auth`, `/users`, `/roles`, `/groups`, `/api-keys`, `/service-accounts` | Login, GBAC management, key management |
| Iceberg REST | `/v1/catalyst/...` | Standard Iceberg REST Catalog (for Trino/Spark/Rust clients) |

> Treat this table as a launchpad. The authoritative parameter and response shapes for every path are in `catalyst-openapi.json` / `/docs`.

### Common first calls

```http
# Is auth on?
GET /auth/status

# List namespaces in a catalog (see openapi.json for exact path/params)
GET /namespaces

# Run a SQL query
POST /query/sql
Content-Type: application/json
{ "sql": "SELECT * FROM baseball.mlb.batting LIMIT 10" }
```

---

## 7. Authorization model (GBAC)

When auth is enabled, access is **Group-Based Access Control**. A credential resolves to an effective permission per module:

- Permission levels per module are **string enums**: `"none"`, `"reader"`, `"contributor"` (not numbers).
- Modules: `catalog`, `ingestion`, `query`, `logs`, `scheduler`, `configurations`, `user_management`, `shield`, `workspaces`, `compute`.
- A user's effective level = MAX(their direct role, roles from their groups, group overrides).

`GET /auth/me` returns the current identity + permission matrix to drive UI gating (shape confirmed from the spec's `CurrentUser` schema):

```ts
type AccessLevel = "none" | "reader" | "contributor";

interface CurrentUser {
  id: string;
  email: string;
  display_name?: string | null;
  role?: { id: string; name: string } | null;          // an object, not a bare string
  groups: { id: string; name: string; role_name?: string | null }[];
  is_super_admin: boolean;
  is_service_account: boolean;
  effective_permissions: {                              // fixed keys, one per module
    catalog: AccessLevel; ingestion: AccessLevel;
    query: AccessLevel; logs: AccessLevel; scheduler: AccessLevel;
    configurations: AccessLevel; user_management: AccessLevel; shield: AccessLevel;
    workspaces: AccessLevel; compute: AccessLevel;
  };
}
```

A `403` means the credential authenticated fine but lacks the module permission — surface that distinctly from a `401` (missing/expired credential).

---

## 8. WebSocket APIs (optional)

Only relevant if the extension embeds a terminal or live events:

| Endpoint | Purpose | Auth |
|----------|---------|------|
| `WS /ws/compute/{workspace_id}/terminal` | Interactive pod terminal (ttyd binary protocol) | JWT sent in the **first frame** as `{"token":"<jwt>"}` — **not** a URL param |
| `WS /ws/event-hub/subscribe/{stream_id}` | Subscribe to Valkey event streams (SSE fallback available) | Bearer token; gated by `event_hub_enabled` flag |

The terminal protocol uses an ASCII command-byte prefix: `'0'` input/output, `'1'` resize/title, `'2'` auth/options.

---

## 9. Security rules to respect

The extension must **never**:
- Disable authentication (toggling the `auth_enabled` flag off, or calling its toggle/PUT endpoints).
- Log or display secrets — API keys, JWTs, S3 credentials. When showing example requests, use a `<YOUR_TOKEN>` placeholder (the Catalyst UI does this in its "API hint" curl previews).
- Delete production data without explicit user confirmation.

Store the user's API key in VS Code **`SecretStorage`**, never in `settings.json` or workspace state.

---

## 10. Quick checklist for the extension project

1. ✅ Commit `catalyst-openapi.json` into the extension repo.
2. ✅ Generate a typed client (`openapi-typescript` or `@hey-api/openapi-ts`).
3. ✅ Add settings: `catalyst.apiUrl` (string) + API key in `SecretStorage`.
4. ✅ On activation, call `GET /auth/status`; only require a key if auth is on.
5. ✅ Inject the credential on every request — `X-API-Key: <pk_live_…>` for API keys (NOT Bearer), `Authorization: Bearer <jwt>` for JWTs.
6. ✅ Decode the columnar response envelope (§5) when rendering data.
7. ✅ Distinguish `401` (credential) vs `403` (permission) in error UX.
8. ✅ Never persist secrets in plain settings; never disable auth.

---

*Generated from Catalyst Platform `main` branch. Spec snapshot: `catalyst-openapi.json` (title "Catalyst AI Datalake API", version 0.1.0, 416 paths). Re-pull the spec from `/openapi.json` to stay current.*
