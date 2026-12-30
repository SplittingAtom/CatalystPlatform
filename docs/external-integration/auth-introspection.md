# Catalyst Token Introspection Contract

**Contract version: 1** · Endpoint: `POST /auth/introspect` · Introduced by CAT-197
(spec *User Service Foundations*, Workstream D)

This is the one language-neutral way to answer *"is this Catalyst credential
valid, who does it belong to, and what may they do?"* Any component or partner
in any language can call it instead of re-implementing JWT validation, API-key
hashing and GBAC permission resolution. The Python Arrow Flight handler and the
Rust Flight server both use it.

The response is shaped after [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662)
(OAuth 2.0 Token Introspection), with Catalyst-specific fields.

---

## 1. Versioning

- Every **active** response carries `"ver": "1"`, the contract version. The inactive response is always exactly `{"active": false}` and has no `ver`.
- **Additive changes do not bump the version.** New optional response fields, new `token_type` or `principal_type` values, new error codes: clients must ignore fields they don't know.
- **Breaking changes bump it.** Removing or renaming a field, changing a field's meaning or type, or changing the caller policy. The server keeps the old version available for at least one release.
- **Clients must fail closed on an unknown version.** Treat any `ver` you don't support as "cannot validate" and deny. The Rust client does exactly this.
- GoTrue-issued JWTs carry no `ver` claim (Catalyst doesn't control their claim set). `ver` versions *this* contract, not the JWT.

| Version | Date | Changes |
|---|---|---|
| 1 | 2026-10-13 | Initial contract |
| 1 | 2026-12-28 | Additive (CAT-357, CAT-358): `token_type` `mcp_oauth` and `mcp_internal`; response fields `aud`, `client_id`, `oauth_scope`; request parameter `resource`. Nothing changes for the three earlier credential types. |

## 2. Credentials

| `token_type` | What | Where it comes from |
|---|---|---|
| `jwt` | Session access token signed by Supabase GoTrue (HS256, shared secret) | `POST /auth/login`, `POST /auth/refresh` |
| `service_key` | Service account API key, prefix `sk_live_` | Admin → Service Accounts |
| `personal_key` | Personal API key, prefix `pk_live_`. Expires after 1 to 365 days, or never, as chosen when it is created. | `/user-api-keys` (self-service) |
| `mcp_oauth` | Access token from MCP sign-in, prefix `cmcp_at_`. Opaque, 1 hour, issued to one application for one person and one MCP server (§2.2). | `POST /oauth/token` after the person consents (see `docs/specs/mcp-sign-in.md`) |

### 2.1 JWT claims (informational)

GoTrue issues the JWTs, and introspection is the supported way to validate them. If you decode one, these are the claims Catalyst relies on:

| Claim | Meaning |
|---|---|
| `sub` | Identity-provider (GoTrue) user id, stored as `users.supabase_id`. **Not** the Catalyst principal id; introspection's `sub` is. |
| `email` | User email at token issue time |
| `exp` / `iat` | Expiry / issued-at (Unix seconds). Introspection verifies `exp` on every call. |
| `aud` | `authenticated` |
| `role` | GoTrue role (`authenticated`); **not** a Catalyst role |
| `user_metadata` / `app_metadata` | GoTrue metadata; not an authorization source |

A JWT whose `aud` is present and is not `authenticated` is rejected (CAT-202, fixed). A JWT with no `aud` claim at all is still accepted.

JWKS publication waits for asymmetric GoTrue signing. Until then, introspection is the only way to validate a JWT without holding the shared secret, and it is the only way to validate API keys at all.

### 2.2 MCP sign-in access tokens (`mcp_oauth`)

A sign-in token is issued for **one MCP server**, named by its public address (the OAuth `resource`), and is active for that server only:

- **The caller must say which server it is.** Send `resource`, the server's address exactly as it is registered, in the JSON or form body (§3). The answer is active only when it equals the token's audience. Without `resource`, or with any other value, the answer is `{"active": false}`.
- A service that sends no `resource` therefore sees every sign-in token as inactive, whatever version it runs. That is deliberate: the REST API, compute and Flight must never accept a sign-in token, and this holds without changing them.
- Check `aud` in the answer as well. It is the same address; comparing it costs nothing and guards against a misconfigured caller.
- **Do not forward the token.** An MCP server exchanges it for a short-lived internal token and calls Catalyst with that (CAT-358).
- The rights are the person's, narrowed twice: never super admin and never `user_management` (the rule personal keys follow), and then by what the person consented to. With `oauth_scope` `read` every module is capped at `reader`; with `write` the person's levels apply. `permissions` and `scope` already reflect this.
- Refresh tokens (`cmcp_rt_`) and authorization codes (`cmcp_ac_`) are never active here.

**Internal tokens (`mcp_internal`, prefix `cmcp_it_`, CAT-358).** An MCP server does not call Catalyst with the sign-in token. It exchanges it at `POST /oauth/token` (RFC 8693 token exchange, authenticated with the server's own service account key; only the server the token was issued for may do so) and receives an internal token: same person, same scope, about five minutes, and dead as soon as the sign-in token it came from is revoked or expires. The API and compute accept it in `Authorization: Bearer`; Flight validates it here. No `resource` is needed, because only Catalyst's own services ever see one. The answer has the same fields as `mcp_oauth`. With `oauth_scope` `read` the API refuses every request that is not a `GET` or `HEAD`, except `POST /query/sql`, which is held to a single `SELECT`. No internal token may use the account and credential endpoints (`/auth/*`, `/oauth/*`, `/api-keys`, `/service-accounts`, `/me/ssh-keys`, `/users`, `/roles`, `/groups`).
- A sign-in token cannot be the *caller* in third-party introspection (§3.1); it gets `401 invalid_client`.

## 3. Request

```
POST /auth/introspect
```

The **subject credential** (the one being introspected) can be sent in any of these positions:

| Position | Example |
|---|---|
| `Authorization` header | `Authorization: Bearer <jwt \| sk_live_… \| pk_live_…>` |
| `X-API-Key` header | `X-API-Key: sk_live_…` |
| JSON body | `Content-Type: application/json` · `{"token": "<credential>"}` |
| Form body (RFC 7662) | `Content-Type: application/x-www-form-urlencoded` · `token=<credential>` |

`resource` may be sent next to `token`, or on its own in a body when the credential is in a header: `{"resource": "https://mcp.example.com/mcp"}`. It is the address of the server asking, it matters only for `mcp_oauth` tokens (§2.2), and it is ignored for every other credential type. A `resource` that is empty, not a string or longer than 2048 characters is a `400`.

`token_type_hint` is accepted and ignored. Cookies and query parameters are **never** read. Bodies over 16 KiB, or with any other content type, are rejected with `400`.

### 3.1 Caller policy

| Request shape | Mode | Who may call |
|---|---|---|
| Credential in a header only, or in the body only | **Self-introspection.** The credential is its own authentication. | Anyone holding the credential |
| Same credential in header and body | Self-introspection | Anyone holding the credential |
| Header credential ≠ body `token` | **Third-party introspection.** The header credential is the caller. | Callers that are active and hold `user_management:read` (super admins included) |

Third-party failures are `401 invalid_client` (the caller credential isn't active) or `403 insufficient_scope` (it lacks `user_management:read`). Neither reveals anything about the subject token.

## 4. Response

Always `Content-Type: application/json` with `Cache-Control: no-store`.

### 4.1 Active: `200`

```json
{
  "active": true,
  "ver": "1",
  "token_type": "jwt",
  "sub": "0f8e2c1a-5b3d-4e6f-9a7b-1c2d3e4f5a6b",
  "principal_type": "user",
  "email": "ada@example.com",
  "display_name": "Ada",
  "is_super_admin": false,
  "groups": [{"id": "3a1b…", "name": "analysts"}],
  "permissions": {"catalog": "contributor", "query": "reader"},
  "scope": "catalog:read catalog:write query:read",
  "exp": 1760400000
}
```

| Field | Type | Meaning |
|---|---|---|
| `active` | bool | Always `true` here |
| `ver` | string | Contract version (§1) |
| `token_type` | string | `jwt`, `service_key`, `personal_key`, `mcp_oauth` or `mcp_internal` (§2). Open set: future types are additive. |
| `sub` | string | **Catalyst principal id**: `users.id` for users, personal keys and sign-in tokens, the service account id for `sk_live_` keys. Use it as the stable identity, and pass this id (not the JWT `sub`) to Shield. |
| `principal_type` | string | `user` or `service_account` |
| `email` | string | User email; service accounts report `<name>@service-account.local` |
| `display_name` | string \| null | |
| `is_super_admin` | bool | User-wide bypass of every permission check. Distinct from the per-module `admin` level (ADR 0001). Always `false` for `personal_key`, `mcp_oauth` and `mcp_internal`. |
| `groups` | array | `{id, name}` of the principal's groups (Shield policy subjects) |
| `permissions` | object | Effective module → access level (`none`/`reader`/`contributor`/`admin`) after GBAC max-merge. Same wire shape as `GET /auth/permissions`. |
| `scope` | string | Space-separated `module:action` permissions the principal holds (ADR 0001 vocabulary), computed by the same `authorize()` the API enforces with. For super admins it's every declared action of every registered module. |
| `exp` | int | Expiry (Unix seconds). Present for `jwt` and `mcp_oauth`; API keys omit it. Personal keys may expire, but their expiry isn't reported. |
| `aud` | string | **`mcp_oauth` and `mcp_internal` only.** The address of the one MCP server the token is for. For `mcp_oauth`, always equal to the `resource` the caller sent. |
| `client_id` | string | **`mcp_oauth` and `mcp_internal` only.** The application the token was issued to: the address of its client metadata document, or a `cmcp_client_…` id. |
| `oauth_scope` | string | **`mcp_oauth` and `mcp_internal` only.** What the person consented to, space-separated: `read`, or `read write`. `write` includes `read`. Use it to answer `403 insufficient_scope`; use `permissions` and `scope` for what the credential may do. |

`scope` keeps one meaning for every credential type: the `module:action` permissions the credential holds. The OAuth scope of a sign-in token is therefore a separate field, `oauth_scope`.

An `mcp_oauth` answer:

```json
{
  "active": true,
  "ver": "1",
  "token_type": "mcp_oauth",
  "sub": "0f8e2c1a-5b3d-4e6f-9a7b-1c2d3e4f5a6b",
  "principal_type": "user",
  "email": "ada@example.com",
  "display_name": "Ada",
  "is_super_admin": false,
  "groups": [{"id": "3a1b…", "name": "analysts"}],
  "permissions": {"catalog": "reader", "query": "reader"},
  "scope": "catalog:read query:read",
  "exp": 1760400000,
  "aud": "https://mcp.example.com/mcp",
  "client_id": "https://app.example.com/oauth/client-metadata.json",
  "oauth_scope": "read"
}
```

### 4.2 Inactive: `200`

```json
{"active": false}
```

This is the **only** inactive response, and it is byte-identical whatever the reason: expired, revoked, malformed, unknown, oversized, deactivated user, a sign-in token asked about without its own `resource`, or an internal error while resolving. Never infer a reason from it.

### 4.3 Errors

| Status | Body | When |
|---|---|---|
| `400` | `{"error": "invalid_request"}` | No credential anywhere, unparseable or oversized body, unsupported content type, non-string `token`, malformed `resource` |
| `401` | `{"error": "invalid_client"}` | Third-party introspection with an inactive caller credential |
| `403` | `{"error": "insufficient_scope"}` | Third-party introspection by a caller without `user_management:read` |
| `429` | `{"error": "rate_limited"}` + `Retry-After` | Per-IP rate limit (§6) |

**Clients must fail closed:** treat every non-`200` response, timeout, transport error or malformed body as "deny".

## 5. Caching and revocation latency

Introspection results may be cached, and the consumers below do:

- Cache **active results only**. Never cache `{"active": false}` or errors.
- Key the cache by a **cryptographic hash** of the credential (e.g. SHA-256), never the raw secret.
- TTL **≤ 60 s**, and never past `exp` when present.
- Bound the cache size.

**Revocation latency equals the cache TTLs.** A revoked API key, deactivated user or permission change can keep working until the caches expire. The server resolves credentials through the API's auth resolution cache (`AUTH_RESOLVED_CACHE_TTL`, default **30 s**). A consumer's own cache adds its TTL on top. Worst case with the defaults below is **≈ 60 s** (30 s server + 30 s Rust Flight). An expired JWT is never served from any cache: `exp` is verified on every server-side resolution and bounds every client cache entry.

**Sign-in and internal tokens (`mcp_oauth`, `mcp_internal`) are not cached server-side at all.** The token, its connection, the application and the person are read on every call, so a revoked connection, a blocked application or a deactivated person is inactive on the next introspection. The consumer's cache is then the whole delay: keep it at **25 s or less** for this token type, so that revocation is seen within 30 seconds end to end.

| Consumer | Cache | Default TTL | Config |
|---|---|---|---|
| API server-side resolution | shared with the auth middleware | 30 s (`mcp_oauth`: none) | `AUTH_RESOLVED_CACHE_TTL` (`AUTH_USER_CACHE_TTL=0` disables positive caching) |
| Isotope | in-process | 25 s | fixed in Isotope |
| Python Flight (`api/services/flight_auth.py`) | in-process; uses the server-side cache directly, no second cache | 30 s | as above |
| Rust Flight (`rust-flight`) | own bounded cache, SHA-256 keyed, positive-only | 30 s | `INTROSPECTION_CACHE_TTL_SECONDS` (1..=60), `INTROSPECTION_CACHE_MAX_ENTRIES` (10000) |

## 6. Rate limits

Introspection is rate-limited per client IP with the same limiter as login (Valkey when available, in-memory otherwise):

| Budget | Counts | Default | Env |
|---|---|---|---|
| Per client IP | every request | 600 / min, 20000 / h | `INTROSPECT_RATE_LIMIT_PER_MINUTE`, `INTROSPECT_RATE_LIMIT_PER_HOUR` |

There is deliberately **no stricter budget for failed attempts**. Credentials are high-entropy (256-bit JWT signatures, random API keys), so one wouldn't slow guessing, and every protected endpoint already distinguishes valid from invalid credentials. A budget that throttles an IP after N inactive results also lets anyone who shares, or spoofs, that IP lock out its valid users (CAT-197 security review).

The client IP is derived as for login (`core/client_ip.py`, CAT-204). `X-Forwarded-For` is honoured **only** when the request also carries the edge secret in `X-Catalyst-Edge`, which the ingress sets on every public route and in-cluster services send themselves; the client is then the right-most hop. Without the secret the header is ignored and the TCP peer is the client. A service that introspects on behalf of end users should forward the end user's IP as a single `X-Forwarded-For` hop together with the edge secret, so one heavy client doesn't spend the shared budget. The Rust Flight server forwards it on its HTTP plane (behind Traefik). On gRPC (:8816, no proxy) it forwards the transport peer and ignores any client-sent `x-forwarded-for`.

## 7. Consumers

### 7.1 Python Arrow Flight (`api/services/flight_auth.py`)

Calls the introspection service in-process (no HTTP hop) and returns the principal `sub` as the Flight peer identity.

### 7.2 Rust Flight server (`rust-flight`, gRPC :8816 + HTTP :8817)

| Env | Default | Meaning |
|---|---|---|
| `FLIGHT_AUTH_MODE` | `introspection` | `introspection`: validate JWT / `sk_live_` / `pk_live_` (via `Authorization: Bearer` or `x-api-key`) through this endpoint. `local_jwt`: **deprecated fallback, kept for one release.** It is the pre-CAT-197 path, validating HS256 JWTs locally with `SUPABASE_JWT_SECRET` and resolving Shield groups per user via `GET /users/by-supabase-id/{id}/groups`. It does not accept API keys. Unknown values fail startup. |
| `INTROSPECTION_URL` | `$PYTHON_API_URL/auth/introspect` | Endpoint |
| `INTROSPECTION_CACHE_TTL_SECONDS` | `30` | 1..=60, validated at startup |
| `INTROSPECTION_CACHE_MAX_ENTRIES` | `10000` | Cache bound |
| `INTROSPECTION_TIMEOUT_MS` | `3000` | Per-call timeout; a timeout denies the request (gRPC `UNAVAILABLE` / HTTP `503`) |

In introspection mode Shield evaluates the introspected principal: its Catalyst `sub`, groups, email and super-admin flag. This matches the Python `/query` path. The caller's credential is forwarded as `Authorization: Bearer` on catalog calls made on its behalf.

**Deploy order:** ship the API image that serves `/auth/introspect` *before* a Flight image in `introspection` mode. Otherwise every Flight request is denied (fail closed). To roll back, set `FLIGHT_AUTH_MODE=local_jwt`.

### 7.3 Isotope (API server)

[Isotope](isotope-sign-in.md), the database product, validates every request's credential here and takes the person and their groups from the answer.

| | |
|---|---|
| Mode | Self-introspection (§3.1): the person's credential in the JSON body with Isotope's address as `resource`, and no caller credential. Isotope needs no permission for it. |
| Accepts | `mcp_oauth` tokens issued for its own address, and `personal_key`. It refuses every other type, session tokens and service keys included. |
| Uses | `ver`, `token_type`, `principal_type`, `sub`, `email`, `display_name`, `groups[].name`, `exp`, `aud`, `client_id`, `oauth_scope` |
| Does not use | `is_super_admin`, `permissions`, `scope`. Its administrators are the members of the group "Isotope Administrators". |

It matches groups by `name`. Changing what `groups[].name` holds would therefore be a breaking change (§1).

## 8. Examples

```bash
API=https://catalyst-api.atom.splittingatom.io

# Self-introspection, header form
curl -s -X POST "$API/auth/introspect" -H "Authorization: Bearer $JWT"
curl -s -X POST "$API/auth/introspect" -H "X-API-Key: $SK_LIVE_KEY"

# RFC 7662 form
curl -s -X POST "$API/auth/introspect" --data-urlencode "token=$PK_LIVE_KEY"

# Third-party: a service account holding user_management:read introspects a user's token
curl -s -X POST "$API/auth/introspect" -H "X-API-Key: $ADMIN_SK_KEY" \
     -H "Content-Type: application/json" -d "{\"token\": \"$USER_JWT\"}"
```

## 9. Non-goals and future work

- This endpoint is not the OAuth 2.0 authorization server. Catalyst has one for MCP sign-in (`/oauth/*`, `docs/specs/mcp-sign-in.md`), and its access tokens are validated here as `mcp_oauth`.
- No JWKS until GoTrue signs asymmetrically.
- Resource-level (namespace/table) authorization isn't in the response; that remains Shield's job.
- `aud` is reported for `mcp_oauth` only. Session tokens and keys are not bound to one service.
