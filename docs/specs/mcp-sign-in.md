---
title: "Sign-in for the foundation's MCP servers"
date: 2026-12-28
product: Catalyst
products: [Catalyst, Foundry, Isotope, Hadron, Kaiju]
status: approved
approved_by: Chris
approved: 2026-12-28
owner: Chris
author: Claude, for Chris
hadron_ticket: CAT-353
hadron_spec: 90dc8a62-29e4-4df9-9006-365ad0ba8cf7
build_tickets: CAT-354 to CAT-361
sources:
  - repo: SplittingAtom/CatalystPlatform
    commit: a6f49abf
  - repo: SplittingAtom/kaiju
    commit: 22f3c192
  - "MCP specification, revision 2026-07-28, authorization pages, read 2026-12-28"
  - "Product/Vision.md, principle 7 and open question 4, as of 2026-12-28"
---

# Sign-in for the foundation's MCP servers

Research and design for CAT-353. No code. It answers one question: how does an MCP client send
a person to sign in and come back with a credential that names them, instead of the person
pasting an API key? API keys stay; this adds a second way in.

Section 6 lists the decisions that were the owner's. All eight were taken on 2026-12-28; D4
went against the recommendation. The owner approved the spec on 2026-12-28.

## 1. What exists today

| Fact | Source |
|---|---|
| The Catalyst and Foundry MCP servers are two binaries from one Go module with one gate. Streamable HTTP, stateless, protocol revisions 2026-07-28, 2025-11-25 and 2025-06-18. | `mcp/cmd/catalyst-mcp`, `mcp/cmd/foundry-mcp`, `mcp/internal/server/handler.go` |
| A request carries `X-API-Key` or `Authorization: Bearer`. The server validates it by calling `POST /auth/introspect` and caches an active answer for up to 60 seconds. | `mcp/internal/auth/credential.go`, `mcp/internal/introspect/` |
| The server makes no authorization decision. It forwards the caller's own credential to the REST API, compute or Flight. | `mcp/internal/auth/credential.go:76-85` |
| A refused request gets `401` with `WWW-Authenticate: Bearer realm="catalyst"` and nothing a client can discover a sign-in from. This was deliberate. | `mcp/internal/server/gate.go:25-27`; decision M22 in `docs/mcp/SPEC.md` |
| Catalyst has no authorization server: no authorize endpoint, no client registration, no signing keys other than GoTrue's shared secret. | Whole repo |
| Introspection accepts three credential types (session token, personal key, service key) and reserves its `token_type` field for "a future MCP OAuth access token". It returns no audience and no client. | `core/introspection.py`, `docs/external-integration/auth-introspection.md` |
| Every session-token check in Catalyst expects the single audience `authenticated`. | `core/identity/supabase_provider.py:43-65` |
| Catalyst already mints its own tokens in two places, and the middleware already special-cases one custom token type. | `services/workspaces/app/session_tokens.py`, `api/routes/iceberg_oauth.py`, `api/middleware/auth.py:710-776` |
| Personal API keys carry an expiry and nothing else: no read-only, no narrowing. They never carry super admin or user management. | `core/user_api_keys_repository.py:660-688` |
| GoTrue is v2.143.0, reachable only inside the cluster. | `k8s/system/supabase-auth.yaml` |
| Kaiju's MCP connections already implement the full client side: authorization code with PKCE, discovery, both automatic registration methods, the `resource` parameter, refresh with rotation. Kaiju tries revision 2026-07-28 first. | `services/server/src/connectors/oauth/` in the Kaiju repo |
| Kaiju refuses an authorization server that does not advertise PKCE, has no field for a pre-registered client, and requires the server's declared resource to equal the connection's address. | Same; `docs/ledger/KOBE-633.md` |

## 2. What the MCP specification requires

Revision 2026-07-28 is the current one. Authorization is optional in the protocol, and clients
still accept static keys, so the existing key path stays legitimate. A server that offers
sign-in must do the following.

| Party | Requirement |
|---|---|
| **MCP server** | Publish Protected Resource Metadata (RFC 9728) naming at least one authorization server, and point to it from the `401` response. |
| | Accept only tokens issued for itself: validate the audience and reject any other. |
| | Not pass the client's token on to another service. |
| | Send `401` for an invalid or expired token and `403` with `insufficient_scope` when the scope is too small. |
| **Authorization server** | Implement OAuth 2.1 with PKCE, publish its metadata including `code_challenge_methods_supported`, match redirect addresses exactly, rotate refresh tokens for public clients, and return the `iss` parameter. |
| **Client registration** | Client ID Metadata Documents: should be supported. Dynamic Client Registration: may be supported, deprecated as of this revision and kept at least twelve months. Pre-registered clients: clients should offer the option. |

Two of these collide with how the MCP servers work today: tokens bound to an audience, and no
pass-through. Section 4.3 deals with both.

What clients do today:

| Client | Automatic registration | Other |
|---|---|---|
| Kaiju | Metadata document preferred, dynamic registration as fallback | No pre-registered client |
| Claude Code | Both | Pre-registered client id; static headers |
| Claude apps | Both | User-entered client; static headers. Needs a publicly reachable server. |
| VS Code | Both | Configured client id |
| Cursor | Dynamic registration only (not confirmed from a primary source) | Static client block; headers |

## 3. Where the authorization server lives

| Option | Customer with no identity provider | Customer on Entra | Kaiju works unchanged | Cost |
|---|---|---|---|---|
| **A. Catalyst is the authorization server** (new code in the Python API) | Yes: people sign in with their Catalyst account | Yes: the sign-in step is Catalyst's existing login, including "Sign in with Microsoft" | Yes | New endpoints and tables in the API; a consent page |
| B. Upgrade GoTrue and use its built-in OAuth server (v2.180 or later, public beta) | Yes | Yes | Partly: dynamic registration only, and no documented support for the `resource` parameter | Needs asymmetric signing keys, which changes the shared secret every service relies on; consent page still ours |
| C. Entra as the authorization server | No | Yes | No: Kaiju's ledger records that Entra omits the PKCE advertisement it requires | Per-customer Entra configuration; audience is a GUID, not the address |
| D. A separate server (Keycloak, Ory Hydra, ZITADEL, Authelia) | Yes, with a second user store or federation back to Catalyst | Yes | Varies | A new component to run; metadata-document support is experimental or paid in each |

**Recommendation: A.** It is the only option that serves a proof of concept with no identity
provider and an Entra customer with one mechanism, and it keeps "Catalyst holds the users"
true. It matches two earlier decisions: the Entra spec chose first-party code in the Python
API over GoTrue's built-in provider (C1), and M22 recorded "when the User Service adds an
authorization server, nothing in `mcp/` changes" as the intended path. It also makes the Entra
follow-up (accepting Entra access tokens, KOBE-635) unnecessary, because an Entra user signs in
to Catalyst through Entra and Catalyst issues the MCP token.

## 4. Design

### 4.1 Flow

```mermaid
sequenceDiagram
    participant C as MCP client (Kaiju, Claude Code)
    participant M as MCP server
    participant A as Catalyst API (authorization server)
    participant U as Person's browser

    C->>M: request without a credential
    M-->>C: 401, WWW-Authenticate with resource_metadata
    C->>M: GET protected resource metadata
    M-->>C: resource = this server's address, authorization server = Catalyst API
    C->>A: GET authorization server metadata
    C->>U: open authorize URL (PKCE, resource, client id)
    U->>A: sign in (password or Microsoft), approve the client
    A-->>C: authorization code (to the client's redirect address)
    C->>A: exchange code (PKCE verifier, resource)
    A-->>C: access token bound to this server, refresh token
    C->>M: request with the access token
    M->>A: introspect
    A-->>M: active, person, groups, audience, scope
    M->>A: exchange for a short internal token
    M->>A: call the REST API as that person
```

### 4.2 The authorization server

- **Where.** In the Python API under `core/oauth/` and `api/routes/oauth.py`, built on the
  same primitives as `core/sso/` (sealing, one-time values, audit). Issuer is the API's public
  origin. One authorization server serves every foundation MCP server.
- **Endpoints.** Metadata at `/.well-known/oauth-authorization-server`, `/oauth/authorize`,
  `/oauth/token`, `/oauth/revoke`, and `/oauth/register` when dynamic registration is on.
- **Sign-in step.** `/oauth/authorize` sends a person without a Catalyst session to the
  existing login page and back. Nothing about password or Entra sign-in changes.
- **Consent.** A page in the Catalyst console shows the client's name, where it will send the
  person back to, the server it wants to reach and the access it asks for. Consent is
  remembered per person, client and server.
- **Clients.** Metadata documents are the primary method. Catalyst fetches the document under
  the same outbound-request rules Foundry already applies to third-party MCP servers
  (`core/compute/mcp_ssrf.py`), and caches it. An administrator can also pre-register a client.
  Any client may connect once a person consents (D4); an administrator can block one. Dynamic
  registration sits behind an administrator switch that is off by default (D3).
- **Grants.** Authorization code with PKCE (S256 only) and refresh. No implicit, no password,
  no client-credentials grant: service accounts keep their keys.
- **Tokens.** Opaque reference tokens with a recognisable prefix, stored hashed, never signed
  tokens. This needs no signing keys and no key-distribution endpoint, makes revocation take
  effect at the next introspection, and fits the rule that introspection is the one validation
  contract. Each access token is bound to one server (the `resource` it was requested for),
  one client and one person.
- **Rights.** A token carries the person's rights narrowed by its scope, and never super admin
  or user management. That is the rule personal keys already follow.

### 4.3 The MCP servers

- **Discovery.** Each server serves its own Protected Resource Metadata and adds
  `resource_metadata` and `scope` to its `401`. The ingress for each MCP hostname gains a route
  for the well-known path. The Go SDK already has helpers for both
  (`auth.ProtectedResourceMetadataHandler`, `auth.RequireBearerToken`, SDK v1.9.1; the repo is
  on v1.8.0).
- **Validation.** Unchanged in shape: the gate introspects. Introspection gains a fourth
  `token_type` and three fields (`aud`, `client_id`, `scope`), which is an additive change
  under contract version 1. The gate rejects a sign-in token whose audience is not this
  server. Keys are unaffected.
- **No pass-through.** Today the server forwards the caller's credential. For a sign-in token
  it must not. The server instead exchanges it for an internal token: it calls the token
  endpoint with its own service credential and the validated token, and receives a token for
  the same person and scope that lives about five minutes and is accepted only by Catalyst's
  own middleware. The Iceberg shim is the precedent for a custom internal token type. The REST
  API, compute and Flight never accept a sign-in token directly, so one that leaks cannot be
  replayed against them. Decided 2026-12-28 (D2).
- **One exception: a model deploy.** A deploy outlives the five-minute token, so the serving
  service makes a temporary personal key of the same person for its own calls to compute
  (CAT-393). The key lives at most two hours and is revoked when the deploy ends. The connected
  application never sees it, and a read-only connection is refused before it is made. The limit
  that remains: disconnecting the application does not stop a deploy that has already started.
  Accepted by the owner, 2026-12-30 (D9).
- **Scope.** A tool that changes something returns `403 insufficient_scope` to a read-only
  token, naming the scope needed.

### 4.4 The other products

| Product | What it does |
|---|---|
| **Foundry** | Same code as Catalyst's server; gets everything above. |
| **Isotope** | Its MCP server is registered as a resource. It validates by introspection, as its spec already says, and checks the audience. The read-only scope can replace the narrow access tokens Isotope planned to issue itself for that purpose (Isotope spec R-API-2); narrowing to one project or database still needs Isotope's own tokens or a later scope design. |
| **Hadron on Kubernetes** | Its new MCP server (HDN-110) is registered as a resource and validates the same way. Hadron keys keep working beside it. |
| **Kaiju** | No change expected. It needs the server's declared resource to equal the connection address, the PKCE advertisement, and the in-cluster address range allowed in its settings if it reaches the servers by private address. One gap is outside this spec: Kaiju cannot give an individual agent its own credential today; an agent's runs use the running person's. |

### 4.5 Administration and revocation

- **Person.** A "Connected applications" list in Settings: client, server, access, last used,
  and a disconnect button.
- **Administrator.** The same list for everyone; blocking a client; the dynamic-registration
  switch;
  a switch that turns sign-in for MCP off and leaves keys working. Web applications that sign
  people in through Catalyst have a switch of their own (CAT-369).
- **Automatic.** Deactivating a person, a password change and an administrator revocation each
  end that person's grants. The two caches between a token and an MCP server add up to about 90
  seconds today; the build should bring this under 30.
- **Audit.** Client registration, consent, token issue, refresh, revocation and refusal are
  written to the existing auth audit log, with ids and codes only.

## 5. Out of scope

Accepting Entra or other provider tokens directly at an MCP server; the enterprise-managed
authorization extension (identity assertion grants); client-credentials for machines; DPoP;
scopes finer than read and write; signing keys and a key-distribution endpoint; replacing
GoTrue; sign-in for the legacy Python MCP server; per-agent credentials in Kaiju.

## 6. Decisions for the owner

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Where the authorization server lives | A Catalyst itself; B GoTrue's built-in; C Entra; D a separate server (section 3) | **A.** Accepted by the owner, 2026-12-28. |
| D2 | How an MCP server calls the API for a signed-in person | Exchange for a short internal token; or let the API accept sign-in tokens directly | **Exchange.** Accepted by the owner, 2026-12-28. Direct acceptance is less code but breaks the specification's pass-through rule and lets a leaked token reach the REST API. |
| D3 | Dynamic client registration | Off; on; on by an administrator switch, default off | **Switch, default off.** Accepted by the owner, 2026-12-28. Kaiju, Claude Code, Claude and VS Code use metadata documents. It is deprecated, and open registration is a standing abuse surface. Cursor may need it. |
| D4 | Which clients may connect | Any client a person consents to; or only clients on an administrator's list | **Decided by the owner, 2026-12-28: any client a person consents to.** The recommendation had been an administrator's list. Because consent is then the only gate, the consent page must show the client's verified address and where it will send the person back to, an administrator can block a client and see every connection, and each first connection by a new client is audited. |
| D5 | Scopes in version 1 | None (full rights); `read` and `write` per server; finer | **`read` and `write` per server.** Accepted by the owner, 2026-12-28. It gives the read-only access personal keys lack, at little cost. |
| D6 | How long a connection lasts | Access token 1 hour. Refresh: capped at the 12-hour sign-on session; or 30 days sliding with a 90-day limit | **30 days sliding, 90-day limit.** Accepted by the owner, 2026-12-28, with both numbers as administrator settings. Checked against the person still being active at every refresh. A 12-hour cap would make every agent reconnect daily. Personal keys already outlive a sign-on session. This is the one place sign-in for MCP is looser than the Entra session cap, which the owner accepted. Known gap: until SCIM exists, a person removed from Entra keeps existing connections for up to 90 days unless an administrator deactivates them in Catalyst. |
| D7 | Who serves the discovery document | Each MCP server; or the API on its behalf (the note in M22) | **Each MCP server.** Accepted by the owner, 2026-12-28. Four servers on four hostnames; the document must sit on the server's own origin. |
| D8 | Order of work | Catalyst and Foundry first, then Isotope and Hadron as their servers are built | **That order.** Accepted by the owner, 2026-12-28. HDN-110 carries a note so Hadron's new server is designed for it. |
| D9 | How a model deploy that was started over a connection reaches compute after five minutes | A temporary key of the person's, held by the serving service; or a longer internal token | **Temporary key, two hours at most.** Accepted by the owner, 2026-12-30 (section 4.3). |

## 7. Build tickets

Filed 2026-12-28 in the `catalyst` project, linked to Hadron spec `90dc8a62`, in this order:
CAT-354 (1), CAT-355 (2), CAT-356 (3), CAT-357 (4), CAT-358 (5), CAT-359 (6), CAT-360 (7),
CAT-361 (8). The prompt for the agent that builds them is
[[Product/Catalyst/Coding Agent Prompt - MCP Sign-in|Coding Agent Prompt - MCP Sign-in]].

1. Schema and repository: clients, grants, codes, tokens; audit event types.
2. Authorization server endpoints and metadata; metadata-document fetching under the outbound
   rules; pre-registered clients.
3. Consent page and the authorize-to-login round trip, password and Entra.
4. Introspection: the fourth token type and the three new fields; contract document updated,
   including the three stale statements found in it during this research.
5. Token exchange and the internal token in the middleware.
6. MCP gate: discovery document, `401` challenge, audience check, exchange, `403` on scope.
   SDK to v1.9.1. Ingress routes for both hostnames.
7. Settings and administration screens; revocation hooks; the off switch.
8. End-to-end tests against Kaiju's client, Claude Code and the repo's existing test OAuth
   client; a setup guide in `docs/mcp/`, which has none today.

## 8. Not verified

| Item | Note |
|---|---|
| Cursor's registration support | Its documentation address redirects; taken from a secondary page. |
| GoTrue's built-in server and the `resource` parameter | Not documented either way; treated as absent. |
| Licences of the servers in option D | Not fetched. |
| That Kaiju works unchanged | Read from its code; not run against a test server. Ticket 8 proves it. |
| The live cluster | Nothing here was checked against running services. |
