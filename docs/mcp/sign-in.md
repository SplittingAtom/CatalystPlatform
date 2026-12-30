# Sign-in for the MCP servers

A person can connect an MCP client to the Catalyst and Foundry MCP servers by signing in, instead of
pasting an API key. The client is given the server's address and nothing else. The person signs in the
way they always do (password or Microsoft), approves what the client may do, and the client is
connected. API keys and session tokens keep working exactly as before.

Design and decisions: [docs/specs/mcp-sign-in.md](../specs/mcp-sign-in.md). The end-to-end tests that
prove this guide: `tests/e2e/sso/test_mcp_sign_in_e2e.py`.

| Server | Address to give a client |
|---|---|
| Catalyst MCP | `https://catalyst-api.<domain>/mcp` |
| Foundry MCP | `https://mcp.foundry.<domain>/mcp` |

The two servers are separate connections. A connection to one is refused by the other.

## Connect Claude Code

```bash
claude mcp add --transport http catalyst https://catalyst-api.<domain>/mcp
claude mcp login catalyst            # opens the browser; add --no-browser to get the address printed instead
```

Sign in, check that the page says **claude.ai** as the application's verified address, and approve.
Claude Code reports `Authenticated with "catalyst"`. `claude mcp logout catalyst` ends it from the
client side; Settings → Connected applications in the console ends it from Catalyst's side.

Claude Code identifies itself by a metadata document on `claude.ai` and listens on a port on your own
computer for the answer. Nothing has to be registered in Catalyst first.

## Connect Kaiju

Add a connector in Kaiju with the server's address and choose to connect with sign-in. Kaiju discovers
the rest. Three things have to be true, all of them Kaiju's own rules:

1. The address is `https` on port 443.
2. Kaiju can fetch the server and the Catalyst API. If Kaiju reaches them at a private address, list
   that range in Kaiju's `KAIJU_MCP_ALLOWED_INTERNAL_CIDRS`.
3. Catalyst can fetch Kaiju's metadata document, `https://<kaiju>/v1/oauth/client-metadata.json`. If
   Kaiju's public name resolves to a private address from where the Catalyst API runs, list the host
   in the API's `OAUTH_CLIENT_METADATA_ALLOWED_HOSTS` (comma-separated, `*` wildcards allowed).

Kaiju asks for read access first. When a tool that changes something is refused, Kaiju asks the person
to approve write access and tries again.

One difference to know about: after a refresh request that times out, Kaiju tries its previous refresh
token once more. Catalyst treats a refresh token presented twice as stolen and ends the connection, as
the OAuth security guidance requires. The person reconnects. This needs a network failure at exactly
the wrong moment and has not been seen in testing.

## Any other MCP client

A client works if it follows the MCP authorization specification:

- It reads the `401` from the server, fetches the discovery document named there, and finds the
  authorization server (the Catalyst API) from it.
- It identifies itself with a **Client ID Metadata Document**: an `https` address that serves its name
  and its redirect addresses. This is the default and needs no setup in Catalyst.
- It uses PKCE with `S256`, sends the `resource` parameter (the server's address), and its redirect
  address matches one in its document exactly. A redirect to the person's own computer
  (`http://127.0.0.1` or `http://localhost`) may use any port.
- It keeps its refresh token and uses each one once.

A client that cannot publish a metadata document has two other ways in, both for an administrator:
a **pre-registered client** (`POST /oauth/admin/clients`), or **dynamic registration**, which is off
unless an administrator turns it on (see below).

## What the person sees

The consent page shows who is signed in, the application, what it asks for, and where the person is
sent afterwards. The application is named by the **address its metadata document was fetched from**.
A name the application merely claims is shown smaller and marked as its own claim. An application an
administrator added by hand is shown as such.

There are two kinds of access per server:

| Access | Means |
|---|---|
| `read` | Tools that look things up. Nothing changes. |
| `write` | Tools that create, change or delete, and `query_sql`. Includes `read`. |

A connection never has more rights than the person, and never super admin or user management, the
same rule personal API keys follow. If a client connected with `read` calls a changing tool, it gets
`403 insufficient_scope` naming `write`, and the person is asked to approve the wider access.

**Settings → Connected applications** lists a person's connections with the application, the server,
the access and when it was last used. **Disconnect** ends one.

## When a connection ends

A connection stops working at the MCP server within 30 seconds when:

- the person disconnects it in Settings, or an administrator ends it;
- the person's account is deactivated or deleted;
- the person's password is changed or reset;
- an administrator blocks the application;
- single sign-on is turned off (connections of people who can only sign in that way);
- the same refresh token is presented twice.

Otherwise an access token lasts one hour and the client renews it silently. A connection that is not
used for 30 days ends, and every connection ends 90 days after it was approved; the person then
approves again. Both numbers are administrator settings.

## Administration

**User Management → MCP sign-in** (super admin):

| Setting | Default | Effect |
|---|---|---|
| Allow sign-in for MCP | on | Off, for the MCP servers: no new sign-ins, sign-in tokens are refused within 30 seconds, renewals answer "try again later". Keys and session tokens are unaffected. Turning it back on restores existing connections. This is the way back if something goes wrong. |
| Allow sign-in for web applications | on | The same, for web applications that sign people in through Catalyst, such as [Hadron](../external-integration/hadron-sign-in.md) and [Isotope](../external-integration/isotope-sign-in.md). Turning one of the two off leaves the other working. |
| Let applications register themselves | off | Dynamic registration. On: any client may register itself at `/oauth/register`. Leave off unless a client you need cannot use a metadata document. |
| Days a connection lasts when unused | 30 | |
| Days before it must be approved again | 90 | |

The same tab lists every application anybody has connected, with **Block** (ends its connections and
refuses new ones) and every connection, with **Disconnect**.

The API reads these settings at most ten seconds after a change.

Which of the two switches governs a resource is its `kind`: `mcp` (the default) or `web`. A web
application is registered with `"kind": "web"`; a later `PUT` without `kind` leaves it as it is.

**Upgrading an install that has one switch:** apply
`docker/supabase/migrations/add_web_sign_in_switch.sql` before rolling out the API image. The new
switch starts with the value the old one has. Then set `"kind": "web"` on each web application already
registered; until then it still answers to the MCP switch.

## Operating an MCP server with sign-in

Each MCP server needs, once:

1. **A service account of its own** in Catalyst, and its key in a Kubernetes Secret
   (`catalyst-mcp-sign-in`, `foundry-mcp-sign-in`; key `service-key`). The server uses it for one
   thing: exchanging a person's sign-in token for a short-lived internal one. It needs no role.
2. **Its resource entry** naming that service account:
   `PUT /oauth/admin/resources/<slug>` with `resource` (the public address, character for character
   what clients connect to), `display_name` (shown on the consent page) and `service_account_id`.
   Only the service account named here may exchange tokens issued for this server.
3. **Three settings on the Deployment**, together or not at all: `MCP_OAUTH_RESOURCE` (the same
   address), `MCP_OAUTH_ISSUER` (the public API origin, no path) and `MCP_OAUTH_SERVICE_KEY` (from the
   Secret). They are in `k8s/system/mcp.yaml` and `k8s/system/foundry-mcp.yaml`, commented out. Without
   them the server behaves exactly as before sign-in existed.
4. **Ingress** for its discovery document, `/.well-known/oauth-protected-resource/mcp`, to the MCP
   server (in `k8s/ingress/`).

An MCP server never forwards a sign-in token. The REST API, compute and the Flight server refuse one
presented to them directly.

## What another product's MCP server must do

For Isotope's and Hadron's MCP servers to accept the same sign-in, each has to:

1. **Be registered** as a resource (step 2 above) with its public address and a service account.
2. **Serve its own discovery document** at `/.well-known/oauth-protected-resource<path>` on its own
   address: `resource` (its address), `authorization_servers` (the Catalyst API origin),
   `scopes_supported` (`read`, `write`), `bearer_methods_supported` (`header`).
3. **Answer an unauthenticated request** with `401` and
   `WWW-Authenticate: Bearer resource_metadata="<that document>", scope="read"`.
4. **Validate by introspection**: `POST <api>/auth/introspect` with the presented token as the bearer
   and `{"resource": "<its own address>"}` as the body. A sign-in token is active only when the
   resource is the one it was issued for. The answer has `token_type: "mcp_oauth"`, `aud`,
   `client_id` and `oauth_scope`, added under contract version 1. Check `aud` equals its own address.
   Cache an answer for no longer than 25 seconds, so that a connection that was ended stops within 30.
5. **Enforce scope**: a changing tool called with `read` only answers `403` with
   `WWW-Authenticate: Bearer error="insufficient_scope", scope="write", resource_metadata="…"`.
6. **Never forward the sign-in token.** A server that calls Catalyst's API on the person's behalf
   exchanges it first: `POST <api>/oauth/token`, form fields
   `grant_type=urn:ietf:params:oauth:grant-type:token-exchange`, `subject_token=<the sign-in token>`,
   `subject_token_type=urn:ietf:params:oauth:token-type:access_token`, with its service account key in
   `X-API-Key`. The answer is a token for the same person and scope that lives about five minutes. A
   server that only serves its own data needs no exchange.
7. **Keep tokens out of logs**, its own and its proxy's.

The Go package `mcp/internal/introspect` and `mcp/internal/server/signin.go` implement all of this
for the Catalyst and Foundry servers and are the reference.

## Troubleshooting

| Symptom | Cause |
|---|---|
| The client says the server does not support sign-in | The server's three settings are missing, or the ingress does not route the discovery document to it. `curl -i -X POST <address>` must answer `401` with `resource_metadata=`. |
| The sign-in page answers `client_metadata_unavailable` | Catalyst could not fetch the client's metadata document: not `https`, a redirect, too large, too slow, or a private address not listed in `OAUTH_CLIENT_METADATA_ALLOWED_HOSTS`. |
| `invalid_target` | The `resource` the client sent is not a registered server address. It must match character for character. |
| Works, then `401` after a minute | The connection was ended (see "When a connection ends"), or sign-in was turned off. |
| `403 insufficient_scope` | The connection has `read` and the tool changes something. Approve `write`. |
| Every sign-in token is refused, keys work | The server's service account is not the one on its resource entry, or its key was rotated. |
