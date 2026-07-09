# User Service Foundations Rebuild

**Status:** In progress — Workstreams F and A implemented 2026-06-12 (B–E pending; A's
SQL migration `19-module-registry.sql` still needs to run against existing databases)
**Date:** 2026-06-12
**Related:** `docs/authentication.md`, `docs/personal-api-keys.md`, `docs/feature-audit-roadmap.md` (Module 1), `docs/specs/saml-sso-spec.md`, Issue #67

## Background

A review of the user management system (auth, users, groups/GBAC, API keys) found
the implementation solid for a single-product, single-tenant app, but identified
two structural problems that compound as Catalyst grows:

1. **The permission model is hardcoded to a fixed module list** with module-level
   granularity only. Adding a Catalyst component today requires lockstep edits to
   the `Module` enum (`models/auth.py`), the `PermissionMatrix` fields, the
   shorthand guards in `api/middleware/permissions.py`, the admin UI permission
   grid (`ui/src/app/user-management/components/permission-matrix.tsx`,
   `constants.ts`), and seed data.
2. **Auth is only consumable from Python.** Token/key validation logic is
   duplicated in the Flight handler (`api/services/flight_auth.py`) and the Rust
   flight server; every new non-Python component re-solves validation. Partners
   have no documented, language-neutral contract.

Notable grounding facts that shape this plan:

- The database already stores permissions as `(module, access)` **string** rows
  in `role_permissions` / `group_permissions` (`core/auth_repository.py`), and
  already tolerates rows for removed modules. The hardcoding is concentrated in
  the Python model layer and the UI — migration risk is low.
- Permission guards (`require_access` and shorthands) have ~66 call sites across
  `api/routes/`.
- Schema changes ship as numbered SQL init scripts in `docker/supabase/init/`
  (next slot: `19-`).
- Supabase GoTrue signs JWTs with a shared HS256 secret; it performs password
  hashing, session lifecycle, and token signing.

## Goals

After this work:

- Adding a new Catalyst component requires **zero changes to auth code**.
- Any component or partner — in any language — can validate credentials and
  check permissions through **documented contracts** (module registry,
  introspection endpoint, identity events) instead of importing Python.

## Non-Goals (deliberately deferred)

OAuth2/OIDC provider, SSO/SCIM, scoped API keys, resource-level
(namespace/table) authorization, multi-tenancy. The foundations make these
cheaper later; they are not in this phase.

---

## Workstream A — Module registry: modules become data

1. **Schema** (`docker/supabase/init/19-module-registry.sql`): a
   `public.modules` table — `key`, `display_name`, `description`, `actions`
   (jsonb, see Workstream B), `is_protected`, `created_at`. Seed with the 10
   current modules (`catalog`, `ingestion`, `query`, `logs`, `scheduler`,
   `configurations`, `user_management`, `shield`, `workspaces`, `compute`).
2. **`core/module_registry.py`** (new): cached read of the registry with
   explicit invalidation; `register_module()` for component startup
   self-registration; pure functions, immutable returns.
3. **`models/auth.py`**: replace the `Module` enum with a validated string type
   (checked against the registry at the API boundary); replace
   `PermissionMatrix`'s ten hardcoded fields with a `dict[str, AccessLevel]`-
   backed model keeping the same `.get()`/`.has_access()` API. The JSON wire
   shape is unchanged (an object keyed by module name), so the web UI and the
   VS Code extension don't break.
4. **`core/permissions.py`**: iterate the registry instead of the enum in
   `calculate_effective_permissions` and `get_accessible_modules`.
5. **`api/middleware/permissions.py`**: keep the generic
   `require_access(module, level)` only; delete the nine
   `require_*_reader/contributor` shorthands and mechanically update the ~66
   call sites.
6. **API + UI**: add `GET /modules` (public-shape like `/auth/status`, or
   reader-gated); `permission-matrix.tsx` and `constants.ts` fetch the module
   list instead of hardcoding it.

**Acceptance test:** register a fake `demo` module in a test, grant a role
`demo: reader`, and verify a `require_access("demo", READER)`-guarded route
works — without touching `models/auth.py`.

## Workstream B — Permission vocabulary: decide `module:action` now, migrate gradually

Storage stays `(module, access)` rows for now. What we lock in is the
*vocabulary*:

1. Each registry entry declares its `actions` (e.g. catalog: `read`, `write`,
   `manage`). `reader`/`contributor` become named **bundles** of actions; add an
   `admin` level mapping to `manage` + all.
2. New check API: `authorize(user, "catalog:write")` in `core/permissions.py`,
   with `has_access(user, module, level)` kept as a shim that expands the
   bundle.
3. A later phase adds per-action grant rows; nothing in this phase requires UI
   changes beyond the `admin` level appearing in the matrix.

This is mostly a design decision plus a thin mapping layer — cheap now, very
expensive after more components ship roles built on the two-level model.
**The vocabulary decision gets a short ADR in `docs/` before implementation.**

## Workstream C — `IdentityProvider` abstraction over Supabase

1. New `core/identity/` package: `provider.py` defines the interface
   (`validate_token`, `get_user`, `create_user`, `set_password`, `delete_user`,
   webhook verification); `supabase_provider.py` absorbs the logic currently in
   `core/supabase_client.py`; factory selected by config.
2. `api/middleware/auth.py` (`_validate_jwt`) and the password/login flows in
   `api/routes/auth.py` call the provider, never Supabase directly. The
   `sync_from_supabase` user-sync becomes a provider-neutral
   `sync_external_identity`.
3. Supabase remains the only implementation — this is decoupling, not
   replacement.

## Workstream D — Token-validation contract (the cross-language story)

1. **`POST /auth/introspect`** (RFC 7662-shaped): accepts a JWT, `sk_live_`, or
   `pk_live_` credential; returns `active`, principal identity,
   `is_super_admin`, and **resolved effective permissions**. Internal components
   and partners validate exactly the same way; permission-resolution logic stops
   being copy-pasted.
2. Document the JWT claims and introspection response in
   `docs/external-integration/` as a versioned contract (`ver` claim).
3. Migrate `api/services/flight_auth.py` and the Rust flight server to
   introspection with a short local cache (~30–60s TTL), replacing their
   duplicated validation logic.

GoTrue signs HS256 with a shared secret today, so JWKS publication waits until
asymmetric signing is enabled; introspection covers every case meanwhile,
including API keys, which JWKS never could.

## Workstream E — Identity events on the Event Hub

`core/auth_events.py`: after each audit-log DB write, publish the corresponding
`AuditEventType` event (user created/deactivated, key revoked, permission
changed, group sync) to the existing Event Hub. Fire-and-forget with logged
failures and a counter metric. This gives future components — and eventually
partner webhooks — a subscription point.

## Workstream F — Hardening quick wins (do first, independent of everything)

- Password minimum 6 → 12 in `models/auth.py` (`SetPasswordRequest`,
  `ChangePasswordRequest`) — length over complexity, NIST-style — with a grace
  path for existing users at next password change.
- Make `_log_permission_denied` (`api/middleware/permissions.py`) stop
  constructing a fresh `AuthRepository` per denial; reuse a module-level
  instance and surface write failures as a metric instead of a swallowed
  warning.

---

## Sequencing and effort

| Order | Work | Size | Depends on |
|-------|------|------|------------|
| 1 | F — hardening | S | — |
| 2 | A — module registry | M-L (call sites are mechanical; UI is the long pole) | — |
| 3 | B — vocabulary | S-M (design decision + mapping layer) | A |
| 4 | C — IdentityProvider | M | — (parallel with A) |
| 5 | D — introspection + contract docs | M (incl. flight migration) | C |
| 6 | E — events | S | — |

Each workstream is TDD'd — the auth module already has the best test coverage
in the repo; extend `tests/unit` and `tests/integration` — and code-reviewed.
The registry and introspection contract also get entries in
`docs/external-integration/CATALYST_API_GUIDE.md`, since the VS Code extension
and partners consume them.

## Risks

- **Registry cache invalidation across API workers** — use a TTL + version
  column, not pub/sub, to start.
- **Rust flight server migration to introspection** — keep its direct-DB path
  as a fallback behind a flag for one release.
- **UI permission grid regression** — snapshot-test it against the seeded
  module list.

---

## Decision: no Rust/Go rewrite in this phase

Considered and rejected for the foundations work:

1. **It isn't a service yet.** User management is routes-plus-repositories
   inside the FastAPI monolith. A rewrite first requires a service boundary —
   and defining that boundary (registry, `authorize()`, introspection, events)
   is exactly what this plan does. Contracts first, language later, if ever.
2. **The pain points are model-shaped, not performance-shaped.** Hardcoded
   modules, coarse permissions, Supabase coupling — none improve in Rust.
   Redesigning the permission model *while* changing language and framework is
   the classic doubled-risk rewrite.
3. **Workstream D removes the performance argument.** Once components validate
   via introspection with a local cache (and later, JWT claims verified at the
   edge), the Python service is off the request hot path almost entirely.
4. **This is the best-tested, most security-critical code in the repo.** A
   rewrite discards exactly the code where discarded maturity costs the most.
5. **GoTrue does the hard crypto.** Password hashing, session lifecycle, and
   token signing live in Supabase; the rewritten part would be mostly CRUD and
   permission math.

**Where Rust/Go does eventually make sense:** the future resource-level
authorization service — a policy decision point every component calls at high
QPS is small, well-specified, and perf-sensitive: the ideal candidate. If that
point is reached, evaluate OpenFGA or SpiceDB (both Go) before writing one.
Identity and user management stay in Python next to the rest of the control
plane; the contracts are language-neutral; the future policy engine is where
polyglot enters.
