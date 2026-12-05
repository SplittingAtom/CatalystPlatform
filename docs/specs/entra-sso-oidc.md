# Catalyst — Single sign-on with Microsoft Entra ID (OIDC)

Status: **all decisions C1–C11 taken by Chris 2026-12-04 (§14); ready for tickets.** Hadron spec `6faf6c44` (draft, awaiting approval); tickets SSO-1 CAT-297, SSO-2 CAT-298, SSO-3 CAT-299, SSO-4 CAT-300, SSO-5 CAT-301, SSO-6 CAT-302, SSO-7 CAT-303, SSO-8 CAT-304 (all backlog). Requested by Chris: "look at how Kaiju/Kobe did the
integration for user auth with Entra. I would like to do the same to add Entra as an SSO IDP."

Modelled on Kobe's spec `docs/specs/sso-oidc-scim.md` (Kobe main `6d03f349`, Hadron spec `d930af9a`,
KOBE-625..634). Kobe's §14a already names Catalyst and Foundry as apps sharing its Entra tenant;
this spec follows those shared-tenant conventions. Decisions taken 2026-12-04 (§14): first-party
OIDC in the Python API (C1), OIDC first and SCIM as a later phase (C2), Catalyst UI **and** Foundry
in v1 (C3).

Supersedes the OIDC-excluded direction of `docs/specs/saml-sso-spec.md` (SAML stays out of scope,
as in Kobe SSO1).

## 1. Today

- **GoTrue v2.143.0** (`k8s/system/supabase-auth.yaml`) issues every user token: HS256 signed with
  `SUPABASE_JWT_SECRET`, `aud=authenticated`, 1-hour access tokens plus refresh tokens. Email +
  password only; `GOTRUE_DISABLE_SIGNUP=true`; no `GOTRUE_EXTERNAL_*` providers.
  `API_EXTERNAL_URL` is the in-cluster `http://supabase-auth:9999`.
- **Login path.** The UI's supabase-js client has a custom fetch that sends password and refresh
  grants to the API (`ui/src/lib/supabase/client.ts:22-58`): `POST /auth/login`, `POST
  /auth/refresh` (`api/routes/auth.py:394,446`), which call GoTrue `/token`
  (`core/identity/supabase_provider.py:652-659`). The API never mints user JWTs.
- **Token consumers, all bound to the one GoTrue secret:** API middleware (`api/middleware/auth.py`,
  via the `core/identity` factory, only `supabase` registered); Foundry BFF (validates GoTrue tokens
  and mints its own `iss=foundry-bff` tokens with the same secret, `services/workspaces/app/
  session_tokens.py`); Shield (HMAC, no audience check); rust-flight and the MCP Go server (both via
  `POST /auth/introspect`).
- **Users.** App `users.supabase_id` → `auth.users.id`. `sync_external_identity`
  (`core/auth_repository.py:794`) links a GoTrue identity to an existing app user **by verified
  email**, else creates one, and **the first user ever becomes super admin**. Admins create users in
  the app DB, then "Set Password" creates the GoTrue identity (`api/routes/users.py:240-275`).
  `users.is_active` exists. Unused columns `idp_id`, `idp_source`, `is_idp_managed` were added by
  `docker/supabase/init/04-gbac-migration.sql:17-24`.
- **Permissions (GBAC).** MAX(user's direct role, roles of the user's groups, group overrides)
  (`core/auth_repository.py:404-505`); membership in `user_groups`.
- **Foundry login** already delegates to the Catalyst login page (`apps/workspaces/src/lib/
  session.ts:181` `catalystLoginUrl()`), then trades the shared-domain `catalyst_token` cookie for
  an httpOnly BFF session (`services/workspaces/app/routes/session.py`, `POST /auth/session`), which
  refreshes hourly without going back to GoTrue.
- **Secrets at rest:** `storage_buckets` credentials are Fernet-encrypted with
  `STORAGE_ENCRYPTION_KEY` (`core/storage_repository.py`).
- **Dependencies already present:** `httpx`, `PyJWT` (with `PyJWKClient`), `cryptography`.

## 2. Proposal in one paragraph

A super admin registers an **Entra ID provider** (tenant ID, client ID, client secret) in Settings →
Authentication, or through a Kubernetes Secret. The Catalyst login page gets **"Sign in with
Microsoft"**, which runs an authorization-code flow with PKCE, `state` and `nonce` **in the Python
API**, validates the ID token against the tenant-pinned issuer, applies **app-role → GBAC group
mappings**, judges **MFA proof**, and then obtains an **ordinary GoTrue session** for the user via
GoTrue's admin API. Because the result is a normal GoTrue access + refresh token, the API
middleware, Foundry BFF, Shield, rust-flight and MCP need no changes to accept SSO users. Identity
is keyed by Entra `oid` (+ `tid`), never email. Local password sign-in keeps working beside SSO, and
the setup super admin is a permanent break-glass account. Foundry gets SSO by the same flow, because
its sign-in already goes through the Catalyst login page. Catalyst stores no Entra access, refresh
or ID tokens.

## 3. Approach and library choice

| Option | Fit |
| --- | --- |
| GoTrue built-in `azure` provider (`GOTRUE_EXTERNAL_AZURE_*`) | Least code. Against it: GoTrue links identities **by email** (the "nOAuth" takeover class Kobe designed around; v2.143 predates GoTrue's `xms_edov` handling); no access to `roles`/`groups` claims for GBAC mapping; no MFA proof check; needs a public `API_EXTERNAL_URL` and exposing GoTrue's callback through Traefik. |
| Authlib (BSD) | Full OIDC client. A new dependency for ~200 lines of flow we can write on what is already installed. |
| **First-party on `httpx` + `PyJWT` + `cryptography` (recommended, C1)** | All three are already direct dependencies. `PyJWKClient` does JWKS fetch and key rotation; `jwt.decode` does `iss`/`aud`/`exp`/`nbf`/`iat` with leeway and an algorithm allowlist. Discovery, PKCE S256 and the code exchange are a few `httpx` calls. Same choice Kobe made (`openid-client`, already in its tree). |

**Session bridge (the one Catalyst-specific piece).** After the Entra side succeeds, the API
obtains a real GoTrue session for the matching GoTrue identity:

1. Ensure a GoTrue user exists for the app user (`POST /admin/users` with `email_confirm: true`, no
   password), and that its email equals the app user's current address (`PUT /admin/users/{id}` if
   the UPN changed).
2. `POST /admin/generate_link {"type": "magiclink", "email": ...}` with the service-role key. This
   **sends no email**; it returns a `hashed_token`.
3. Immediately `POST /verify {"type": "magiclink", "token_hash": ...}` server-side, which returns
   `access_token` + `refresh_token` + `session_id`.
4. Return those to the browser exactly as `POST /auth/login` does today (same cookie sync), so the
   UI and the shared `catalyst_token` cookie behave identically.

The magic-link token never leaves the API pod. SSO-1 verifies that v2.143 supports `token_hash`
verification and the no-email `generate_link`; if not, the fallback is upgrading GoTrue, **not**
minting HS256 tokens ourselves (minting would bypass GoTrue's refresh-token rotation and
`auth.sessions` revocation).

## 4. Provider configuration

**Table `sso_providers`** (Supabase App DB): `id`, `slug` (unique, URL-safe), `display_name`,
`kind` (`entra` only in v1; column kept for generic OIDC later), `tenant_id` (GUID, required),
`client_id`, `client_secret_enc` (Fernet, new key `SSO_ENCRYPTION_KEY`; refused if unset),
`access_claim` (`roles` default | `groups`), `require_mfa` (bool, default false, C9), `acrs_value`
(default `c1`), `allowed_email_domains` (text[]), `jit_provisioning` (bool, default true),
`max_session_hours` (int, default 12, C10; null = no cap), `enabled`, `managed_by` (`console` | `secret`), `created_by`,
timestamps.

- **Issuer is built, never typed:** `https://login.microsoftonline.com/<tenant_id>/v2.0`. A tenant
  ID that is not a GUID, or `common` / `organizations` / `consumers` / `{tenantid}`, is refused at
  save (port Kobe's `issuer.ts` checks).
- **Settings → Authentication → Single sign-on** (super admin only, permission `auth.sso.manage`):
  list, add, edit, enable/disable, delete (only when no identity is linked). While any identity is
  linked, `tenant_id` can't change (`409 identity_settings_locked`). The form shows the **redirect
  URI to paste into the Entra app registration**:
  `https://catalyst-api.atom.splittingatom.io/auth/sso/callback/<slug>`. Saving runs discovery and
  refuses with the reason (unreachable, issuer mismatch, tenant mismatch).
- **Config as code:** a provider can instead come from a Kubernetes Secret
  (`catalyst-sso-<slug>`: `tenant_id`, `client_id`, `client_secret`) referenced by env
  `SSO_PROVIDERS_FROM_SECRET=<slug>[,...]`, upserted at API start with `managed_by: secret`, shown
  read-only (mappings stay editable). Its secret is never copied into the database.
- **Kill switch:** env `SSO_ENABLED=false` hides and refuses every provider without a DB change
  (§9).

## 5. Sign-in flow

All routes live on the API under `/auth/sso/*` (already routed by Traefik on
`catalyst-api.atom.splittingatom.io`).

1. **Discovery.** Fetch `<issuer>/.well-known/openid-configuration`; require `issuer` to equal the
   built issuer exactly and `code` in `response_types_supported`; https endpoints only. Entra
   supports S256 without advertising it, so the preset assumes it. Cache 1 hour; `PyJWKClient`
   refetches JWKS on an unknown `kid` (at most once a minute). Outbound calls go only to
   `login.microsoftonline.com`.
2. **Start** `GET /auth/sso/start/<slug>?returnTo=<url>`. `returnTo` is either a relative path on
   the Catalyst UI origin (`/`, never `//` or `/\`) or an absolute `https` URL whose host is in
   `SSO_RETURN_HOSTS` (default `catalyst.atom.splittingatom.io,foundry.atom.splittingatom.io`).
   Anything else becomes `/`. Generate PKCE verifier, `state`, `nonce`; seal `{slug, verifier,
   nonce, returnTo, linkIntent?, exp}` with Fernet (`SSO_ENCRYPTION_KEY`) into cookie
   `__Host-catalyst-sso` (HttpOnly, Secure, SameSite=Lax, 10 minutes); `state` = hash of the
   sealed cookie. Redirect to the authorize endpoint with `response_type=code`, `scope=openid
   profile email`, `prompt=select_account`, the S256 challenge, and (when `require_mfa`) the
   `claims` parameter `{"id_token":{"acrs":{"essential":true,"value":"<acrs_value>"}}}`.
3. **Callback** `GET /auth/sso/callback/<slug>`. Open and delete the cookie; compare `state`;
   check the `iss` response parameter when present (RFC 9207); exchange the code with the verifier
   (`client_secret_post`). Validate the ID token: signature via JWKS, **RS256 only** (never `none`
   or HS*), `iss` == built issuer, `aud` == `client_id`, `tid` == `tenant_id`, `nonce`, `exp`/`nbf`/
   `iat` with 60 s leeway. `auth_time` is recorded but **not** enforced: Entra sets it to the user's last
   credential entry, which can be days old for anyone with an existing Entra session; `nonce` plus
   `iat`/`exp` already prove the token is fresh (changed 2026-12-05 after review). Claims come only from the
   validated ID token; UserInfo and Microsoft Graph are not called.
4. **Identity** key = (`provider_id`, `oid`). Lookup in `sso_identities`:
   - **Found** → that user. `users.is_active = false` → refused (`deactivated`).
   - **Not found, an app user has the same address** → never auto-linked (§6).
   - **Not found, no such user** → if `jit_provisioning` and the mapping (§7) yields at least one
     group, create the app user (name from `name`, `idp_source='entra'`, `is_idp_managed=true`,
     **no direct role**) and the identity (`linked_via: jit`). **Never** run the "first user
     becomes super admin" rule on this path. Address: `email` only when `xms_edov` is true, else
     the UPN (`upn`, then `preferred_username`); verified only when its domain is in
     `allowed_email_domains`. Otherwise refuse (`no_access`).
5. **Mapping** (§7), then **MFA** (§8), then the **session bridge** (§3). Write
   `sso_sessions` (`gotrue_session_id` PK, `provider_id`, `user_id`, `mfa_satisfied`, `acrs`,
   `auth_time`, `expires_at`), store the GoTrue session under a **one-time code** (Valkey, 60 s,
   single use) and redirect to `<UI>/login/sso?code=…`. The code is **bound to the browser**: the
   callback also sets cookie `__Host-catalyst-sso-x` on the API host, whose hash is stored with the
   code, and `POST /auth/sso/exchange` (called by the UI with credentials) requires it. A code
   copied to another browser is useless (login CSRF, review 2026-12-05). The UI then finishes the
   supabase-js session from the tokens, as after a password login, and goes to `returnTo`.
6. **Audit** (`auth_audit_log`): `auth.sign_in.succeeded {method: "sso", provider}` or
   `auth.sign_in.failed {method: "sso", reason}`, reasons `state_invalid`, `token_invalid`,
   `tenant_mismatch`, `no_access`, `mfa_missing`, `link_required`, `deactivated`,
   `groups_overage`, `link_not_possible`, `link_unavailable`. Failures redirect to
   `/login?sso_error=<code>` with a plain message, never token contents. The page says an account
   exists only to someone whose address is verified in an allowed domain:
   - the link prompt (`link_required`)
   - `link_unavailable`: a passwordless account the token can't link

   Every other refusal reaches the browser as `not_allowed`. The audit row adds a precise `detail`,
   plus `diagnostics` (the address and its source, the verification flags, the claims missing for an
   expected link, and the access values received). The browser never sees these. See
   `docs/sso-entra-setup.md` §5.

Rate limits (Valkey, per IP): `/auth/sso/start/*` 20/min, `/auth/sso/callback/*` 20/min,
`/auth/sso/link/*` 5/min.

**Foundry.** No new Foundry flow. Foundry's "sign in" already goes to `catalystLoginUrl()`; it gains
`?returnTo=<foundry URL>`, the Catalyst login page passes it to `/auth/sso/start`, and on return the
shared-domain `catalyst_token` cookie lets Foundry's `POST /auth/session` establish its BFF session
as it does after a password login.

## 6. Account linking

**Table `sso_identities`**: `provider_id`, `subject` (`oid`), `tenant_id`, `user_id`,
`linked_via` (`jit` | `local_proof` | `admin_expected`), `email_at_link`, `linked_at`,
`last_sign_in_at`. Unique (`provider_id`, `subject`) and (`provider_id`, `user_id`). Also mirrored
into `users.idp_id` / `idp_source` for display.

Email is **not** proof (Entra's `email` claim is user-editable unless `xms_edov`). Linking needs:

- **Local proof (default).** The callback finds an unlinked identity whose address matches an app
  user with a password. The login page says "An account with this address exists. Sign in with
  your Catalyst password to link it." Offered only when the Entra address is **verified** (§5.4).
  A sealed link intent (provider, oid, address, 10 minutes) is held in Valkey and referenced by the
  browser-bound cookie `__Host-catalyst-sso-link`, never by a URL. The login page shows which
  Microsoft account will be linked (`GET /auth/sso/link-intent`) and the user must confirm; the next
  successful password sign-in **as that same user**, from that browser, with `sso_link_confirm`,
  writes the link (`local_proof`). A different user signing in discards the intent. The prompt does
  reveal that a verified tenant address has a Catalyst account; accepted, since only the holder of
  that verified tenant identity can see it.
- **Admin-expected link (migrations).** Settings → Users → a user → **Expect SSO link**: the next
  SSO sign-in from that provider whose address matches **and** is in `allowed_email_domains` **and**
  carries `xms_edov: true` links automatically (`admin_expected`, single use, 14-day expiry).
- **Unlink**: user (Profile → Sign-in methods) or super admin. Unlinking deletes that user's SSO
  sessions. A user can't unlink their only sign-in method.

**`sync_external_identity`** keeps its email linking for GoTrue password identities only; the SSO
path never calls it.

**SSO-only users have no local password** (Kobe SSO9). Users created by JIT get a GoTrue identity
with no password. The API refuses "Set Password" and `POST /auth/change-password` for them
(`403 sso_only_account`), and the GoTrue password-recovery path is closed for them (the API's
recovery route checks `is_idp_managed`), so a mailbox owner can't get round Entra.

**Break-glass.** Password sign-in never depends on Entra. The setup super admin
(`users.setup_super_admin`, backfilled to the earliest super admin) can never be linked away from
its password, converted to SSO-only, or have its password removed by any SSO flow; a test proves it
signs in with Entra unreachable.

## 7. App-role → GBAC group mapping

**Table `sso_access_mappings`**: `provider_id`, `claim_value` (an app-role value, or a group object
ID when `access_claim: groups`), `group_id` → `groups`, `created_by`, timestamps. Unique
(`provider_id`, `claim_value`, `group_id`). Edited in the provider's **Access mappings** section.

- **Recommended claim: app roles.** In the Catalyst Entra app registration, define app roles
  following the shared-tenant scheme (seeded set in C11: `Catalyst.DataEngineer`, `Catalyst.Viewer`, ...),
  assign Entra groups to them, and turn on "Assignment required". Map each to a GBAC group.
- **Groups overage** (`_claim_names.groups` / `hasgroups`): no Graph call; refuse with
  `groups_overage` and show the fix (use app roles, or emit "Groups assigned to the application").
  Phase 2 (SCIM) serves overage users from SCIM memberships, as in Kobe.
- **Ceiling.** Super admin is the per-user flag `public.users.is_super_admin`, not a role, so no
  group membership can grant it and mappings never write that flag. Because user-management rights
  are an escalation path, a mapping may also not target **Platform Administrators** (the
  super-admin group by convention) or any group whose role or group overrides grant `contributor`
  or `admin` on module `user_management` (`409 mapping_escalation`; skipped and logged at apply
  time if the group gained such rights later). Super admin stays a manual assignment (Kobe SSO6).
- **Applying** `apply_idp_access(user_id, provider_id, claim_values)` on every SSO sign-in:
  1. Desired groups = union of groups matched by the claim values.
  2. IdP-managed memberships are `user_groups.added_via = 'idp:<provider_id>'` (new nullable
     column). Desired without a row → insert; managed rows not desired → delete.
  3. **Manual rows win.** A membership with `added_via IS NULL` is never changed or removed by a
     mapping. In Settings → Groups, managed rows show "Managed by Entra" and can't be removed by
     hand; **Take over** makes one manual (audited).
  4. **No access.** An existing user whose claims match nothing loses their managed rows; the
     sign-in is refused (`no_access`) if they are left with no group and no direct role.
- A mapping change applies to linked users at their next sign-in (until SCIM, Phase 2). The
  middleware's permission cache is invalidated for affected users.

## 8. MFA trust

Catalyst has no local second factor today, so Entra's MFA is the only one.

- `require_mfa` (default **false**, C9; when on): the authorize request asks for the auth context `acrs_value`
  (default `c1`). The admin creates a Conditional Access **authentication context** `c1` requiring
  MFA, and a policy targeting the Catalyst app (one policy shared across the tenant's apps, per
  Kobe §14a). The ID token satisfies the rule when `acrs` contains `acrs_value`, or `amr` contains
  any of `mfa`, `hwk`, `swk`, `fido`, `otp`, `sc`.
- Not proven → refused (`mfa_missing`, "Your organization's sign-in did not include multi-factor
  authentication. Ask your Entra admin to apply the Catalyst Conditional Access policy.").
- `require_mfa: false` → allowed, `sso_sessions.mfa_satisfied = false` recorded.
- SSO-3 verifies the `acrs` preset against a real tenant (Kobe parked the equivalent ticket for want
  of an Entra P1 tenant; Conditional Access needs P1).

## 9. Sessions and revocation

- SSO sessions are ordinary GoTrue sessions plus an `sso_sessions` row keyed by the JWT's
  `session_id` claim. No Entra refresh token is kept, so access never silently outlives Entra
  beyond the caps below.
- **`max_session_hours`**: `POST /auth/refresh` (the API already proxies every refresh) refuses
  refresh for an SSO session past its cap and deletes the GoTrue session. The Foundry BFF's
  `POST /auth/refresh` must enforce the same rule, because it mints tokens without returning to
  GoTrue: it calls `POST /auth/introspect` (or a new `GET /auth/sso/session-valid`) for sessions
  whose token carries an SSO `session_id`, and refuses when the API says the session ended.
- **Deactivation** (`users.is_active = false`, set by an admin; by SCIM in Phase 2) deletes the
  user's rows in `auth.sessions` / `auth.refresh_tokens` (same Supabase DB) and their
  `sso_sessions`, and revokes their BFF sessions (Valkey denylist). Access tokens already issued
  expire within the 1-hour GoTrue lifetime; the middleware's existing `is_active` check refuses them
  sooner on the API.
- **Kill switch** `SSO_ENABLED=false`: SSO routes 404, refresh refused for every session with an
  `sso_sessions` row, and those GoTrue sessions deleted at API start. Password sessions untouched.
- **Provider disabled/deleted or identity unlinked** → that provider's sessions deleted.
- Signing out of Catalyst doesn't sign out of Entra (front/back-channel logout out of scope).

## 10. Network and egress

The API pod calls `login.microsoftonline.com` (discovery, JWKS, token endpoint) over HTTPS. The
`catalyst` NetworkPolicies are ingress-only (checked live 2026-12-04: `api`, `duckdb-query`,
`valkey`), so no egress change is needed; if egress is ever restricted, allow the api pods 443 out.
GoTrue is called only in-cluster, so `API_EXTERNAL_URL` does not change. The redirect URI is on the
existing public API host; no new ingress.

## 11. Audit

New `auth_audit_log` event types (migration next to `docker/supabase/init/24-audit-event-types-
gbac.sql`): `auth.sso.provider.created|updated|deleted|enabled|disabled`,
`auth.sso.mapping.created|deleted`, `auth.sso.mapping_escalation_refused`,
`auth.sso.link.created {method}` / `.removed`, `auth.sso.link_expected`,
`auth.sso.membership.added|removed {group_id, via: "idp"}`, `auth.sso.membership.taken_over`;
`auth.sign_in.*` gains `method: "sso"`. Payloads carry ids and codes only, never claims or tokens.

## 12. Threat model

| Threat | Mitigation |
| --- | --- |
| Entra tenant compromise | Bounded by mappings: no mapping reaches super admin; manual memberships untouched; setup super admin is local-only break-glass; `SSO_ENABLED=false` kill switch; every change audited. |
| Token replay / code injection | PKCE S256, sealed single-use `state` cookie, `nonce`, RFC 9207 `iss`, 60 s leeway, ID token only from the token endpoint over TLS; one-time code bound to the browser by cookie. |
| Token from another tenant | Tenant-pinned issuer; `iss` and `tid` must match; multi-tenant authorities refused at save. |
| Takeover via unverified email (nOAuth) | Identity keyed on `oid`; linking needs local proof or admin expectation + verified domain + `xms_edov`; SSO path never calls email-linking `sync_external_identity`; SSO-only users can't set or recover a password. |
| First-user super-admin on JIT | The rule never runs on the SSO path; a test proves an empty-DB SSO sign-in gets no super admin. |
| Session bridge abuse | `generate_link` needs the service-role key (API only); the token is verified in-process and never sent to a browser or mailbox. |
| Open redirect | `returnTo` relative, or https on the `SSO_RETURN_HOSTS` allowlist; errors go to fixed pages. |
| Login CSRF / fixation | `state` tied to the browser cookie; fresh GoTrue session each sign-in. |
| Outliving Entra deactivation | `max_session_hours` enforced on both refresh paths (API and Foundry BFF); admin deactivation kills sessions at once; SCIM in Phase 2. |
| Secret disclosure | Client secret Fernet-encrypted or held in a k8s Secret; never returned by the API; no Entra tokens stored. |

## 13. Out of scope (v1)

SAML; generic (non-Entra) OIDC providers (schema allows it later); SSO-only enforcement / disabling
password login; certificate credentials (`private_key_jwt`); IdP-initiated sign-in; front/back-
channel logout; Microsoft Graph; mapping to super admin; email-first provider discovery; moving
Kobe's Catalyst MCP connector to Entra tokens (Kobe KOBE-635: Catalyst would expose an API scope on
its registration and accept Entra access tokens for that audience; a follow-up spec).

**Phase 2: SCIM 2.0** (C2), designed as in Kobe §10: per-provider `/scim/v2/<slug>` with hashed,
rotatable bearer tokens; Users (`externalId` = `oid`, immutable) and Groups; `active: false` →
deactivate and kill sessions at once; SCIM never deactivates super admins and reactivates only users
SCIM deactivated (Kobe SSO8, SSO11); group memberships feed `apply_idp_access` and serve overage
users. Its own tickets after Phase 1 ships.

## 14. Decisions

- **C1 (Chris, 2026-12-04): first-party OIDC in the Python API**, ending in a real GoTrue session;
  GoTrue's built-in Azure provider rejected.
- **C2 (Chris, 2026-12-04): OIDC first, SCIM later** (Phase 2 of this spec).
- **C3 (Chris, 2026-12-04): Catalyst UI and Foundry in v1**, Foundry via the shared Catalyst login.
- **C4 (Chris, 2026-12-04): mappings never grant super admin** (nor user-management rights, §7
  ceiling); refused with `409 mapping_escalation`; super admin is manual only.
- **C5 (Chris, 2026-12-04): no MFA proof → refused** when the provider has `require_mfa` on
  (`mfa_missing`); no fallback, since Catalyst has no local second factor.
- **C6 (Chris, 2026-12-04): Entra-created users have no local password.** Set Password,
  change-password and recovery return `403 sso_only_account`; linked password users keep theirs.
- **C7 (Chris, 2026-12-04): manual memberships win; managed ones are locked until Take over**
  (audited), as in §7.
- **C8 (Chris, 2026-12-04): the setup super admin is a permanent local break-glass account**
  (§6), signing in by password with Entra unreachable; proven by a test.
- **C9 (Chris, 2026-12-04): `require_mfa` defaults to off.** No P1 tenant to verify the `acrs`
  preset against yet. Sessions record `mfa_satisfied = false`; the MFA rule is still built and
  tested against the mock IdP, and is switched on per provider once verified on a real P1 tenant
  (parked follow-up).
- **C10 (Chris, 2026-12-04): `max_session_hours` defaults to 12**, enforced on both the API and
  Foundry BFF refresh paths.
- **C11 (Chris, 2026-12-04): seeded app roles mirror the seeded GBAC roles**:
  `Catalyst.DataEngineer`, `Catalyst.BusinessAnalyst`, `Catalyst.DataScientist`, `Catalyst.Viewer`,
  each mapped to the existing GBAC group carrying that role (Data Engineers, Business Analysts,
  Data Scientists, Viewers; skipped if absent). `Catalyst.PlatformAdmin` is **not** seeded: Platform
  Administrators is the super-admin group and the §7 ceiling refuses it. Seeded as editable mappings
  when the first provider is created.

## 15. Tickets (Phase 1)

- **SSO-1 Spike + migrations**: prove the GoTrue v2.143 session bridge (`generate_link` no-email +
  `token_hash` verify) or file the GoTrue upgrade; tables `sso_providers`, `sso_identities`,
  `sso_access_mappings`, `sso_expected_links`, `sso_sessions`; `user_groups.added_via`;
  `users.setup_super_admin` + backfill; audit event types; fresh-install mirror in
  `docker/supabase/init/`. AC: migrations apply to a copy of the live schema; bridge returns a
  working session that the BFF and `/auth/introspect` accept.
- **SSO-2 Provider configuration** (1): CRUD API + Settings page, Fernet sealing, issuer building
  and multi-tenant refusal, discovery validation, Secret-managed providers, kill switch, NetworkPolicy
  egress. AC: `common` refused; secret never returned; Secret provider read-only; `SSO_ENABLED=false`
  hides all.
- **SSO-3 OIDC sign-in** (1, 2): start/callback, PKCE/state/nonce cookie, ID token checks, JIT rule
  (no first-user super admin), session bridge, `sso_sessions`, login button + error codes, rate
  limits, audit, MFA rule. AC: tampered/replayed `state`, wrong `nonce`/`aud`/`iss`/`tid`, expired
  token, `alg: none` and HS256 all refused; unmapped identity gets no user; `returnTo=//evil` lands
  on `/`; deactivated user refused; MFA-less token refused when required.
- **SSO-4 Mapping engine** (1): `apply_idp_access`, mapping CRUD UI, super-admin ceiling, managed
  rows + Take over in Settings → Groups, permission-cache invalidation. AC: each §7 rule has a DB
  test.
- **SSO-5 Linking + SSO-only guards** (3): local-proof link, admin-expected link, unlink, password
  set/change/recovery refused for SSO-only users, setup super admin protections. AC: same email
  never auto-links; break-glass sign-in works with Entra unreachable.
- **SSO-6 Sessions + Foundry** (3): `max_session_hours` on API refresh and BFF refresh, deactivation
  kills GoTrue + BFF sessions, kill-switch start-up purge, Foundry `returnTo` round trip. AC: capped
  session can't refresh on either path; Foundry sign-in via Entra lands back in Foundry signed in.
- **SSO-7 Mock Entra IdP + E2E** (3): port Kobe's `e2e/sso/mock-entra.mjs` (tenant issuer,
  `oid`/`tid`, `roles`/`groups`, overage, `acrs`, bad-token modes) as an in-cluster test deployment;
  Playwright: SSO button, JIT, refusal, link flow, Foundry round trip.
- **SSO-8 Docs** (all): `docs/authentication.md` SSO section; `docs/sso-entra-setup.md` (app
  registration, redirect URI, app roles, optional claims `xms_edov` + `acrs`, auth context,
  Conditional Access, "Assignment required", egress); shared-tenant conventions linking Kobe §14a;
  `docs/specs/saml-sso-spec.md` marked superseded for OIDC.
