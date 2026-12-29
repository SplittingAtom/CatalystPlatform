# ADR 0001: `module:action` permission vocabulary

- **Status:** Accepted
- **Date:** 2026-10-13
- **Ticket:** CAT-195 (spec `d45900dd`, User Service Foundations, Workstream B)
- **Builds on:** the module registry (Workstream A, `public.modules`,
  `core/module_registry.py`)

## Context

Permissions are stored as `(module, access)` rows in `role_permissions`,
`group_permissions` and `service_account_permissions`. `access` is the
PostgreSQL enum `access_level` (`none`, `reader`, `contributor`). Route guards
call `require_access(module, level)` (about 66 call sites), which calls
`core.permissions.has_access`.

Two levels with one ordering cannot express "may administer this module but is
not a platform super admin", and every new component that needs a finer check
would invent its own. The spec asks us to fix the *vocabulary* now, while
storage stays as `(module, access)` rows. Per-action grant rows are a later
phase.

## Decision

### 1. Permission string grammar

A permission is the string `module:action`:

```
permission = module ":" action
module     = [a-z][a-z0-9_]{1,63}     ; MODULE_KEY_PATTERN, the registry key
action     = [a-z][a-z0-9_]{0,31}
```

- Exactly one `:`. No whitespace, no uppercase, no wildcards (`*` is reserved
  for a later phase and is malformed today), no surrounding padding.
- Matching is exact and case-sensitive. A string that does not match is
  **malformed**.

### 2. Actions are declared by the registry

Each registry entry declares its `actions` (the existing `public.modules.actions`
JSONB column, default `["read", "write", "manage"]`). The modules the
platform ships with (`SEED_MODULES`) use the default set, except `directory`
(CAT-367), which declares only `read`.

Rules for a declared action list, enforced in `ModuleDef` and at
`POST /modules`:

- non-empty, with no duplicates, and every name matches the `action` grammar;
- the bundle names `none`, `reader`, `contributor` and `admin` cannot be used
  as action names, so a bundle can never be mistaken for an action.

A database row whose action list breaks these rules stays registered but is
treated as declaring **no** actions, and an error is logged.

- `authorize()` denies every action on that module, which is fail closed.
- Existing `require_access(module, level)` guards are unaffected.
- The rest of the registry keeps loading.

Skipping the row would unregister the module and silently change those
guards. Failing the whole read would drop every runtime-registered module
to the seed fallback. An empty action tuple is this inert form only:
registration always requires at least one action.

### 3. Access levels are named bundles of actions

Each action has a **tier**, the lowest access level that includes it:

| Action | Tier |
|---|---|
| `read` | `reader` |
| `manage` | `admin` |
| any other declared action (`write`, `run`, `publish`, ...) | `contributor` |

A level's bundle on a module is every declared action whose tier is at or
below that level:

| Level | Bundle (default actions) |
|---|---|
| `none` | {} |
| `reader` | {read} |
| `contributor` | {read, write} |
| `admin` | {read, write, manage} |

The bundles are computed from the registry's declared actions. Nothing is
hardcoded per module. A module that declares `["read", "run", "publish",
"manage"]` gets reader = {read}, contributor = {read, run, publish}, and
admin = all four.

The order is `none < reader < contributor < admin`. `admin` is a new
`AccessLevel` value that ranks above `contributor`, so the existing max-merge
in `calculate_effective_permissions` (direct role, group roles, group
overrides; the highest wins) works for it unchanged.

### 4. `admin` is not `is_super_admin`

- `admin` is a **per-module** grant, stored like any other level. It gives the
  module's `manage`-tier actions on that module only. It does not bypass the
  registry, does not reach other modules, and does not make a user a
  platform administrator.
- `is_super_admin` is a **user flag**. A super admin bypasses every check:
  unknown module, undeclared action, and missing grant. `authorize()` and
  `has_access()` both return `True` for a super admin given a well-formed
  permission. This is the same as today's `has_access`, which already lets
  super admins through for unregistered modules.
- The *matrix* reported for a super admin (and for the anonymous user when
  auth is disabled) stays all-`contributor`. This keeps the wire shape and the
  existing tests the same. The bypass, not the matrix, is what grants access.
  Changing that report to `admin` is cosmetic and deferred.

### 5. Check API

- `authorize(user, "module:action") -> bool` in `core/permissions.py` is the
  vocabulary-level check. It never raises.
- `has_access(user, module, level)` stays, as the bundle-form shim: "does the
  user hold bundle `level` on `module`". Both functions go through one gate
  (`_holds_level`). That gate owns the super-admin bypass and the
  registry-membership check. `authorize` maps the action to its tier first,
  after checking the string's form and that the module declares the action.
  For a module with the default action set this gives exactly:

  | `has_access(u, m, …)` | equals |
  |---|---|
  | `READER` | `authorize(u, "m:read")` |
  | `CONTRIBUTOR` | `authorize(u, "m:write")` |
  | `ADMIN` | `authorize(u, "m:manage")` |

  A parity test enforces this. `has_access` does **not** build a canonical
  action string and call `authorize` with it. That would change behaviour for
  a runtime-registered module that declares no `write` action. Today such a
  module's `require_access(m, CONTRIBUTOR)` guards work, and they must keep
  working. The level form also covers `NONE`, which has no action. So "no
  behaviour change for existing levels" holds by construction, and the
  existing `test_permissions*.py` suites run unmodified.
- `require_permission("module:action")` is the route-guard form of
  `authorize`, for new routes. Existing `require_access` call sites are not
  touched.

### 6. Unknown and malformed input fails closed

| Input | `authorize()` | Route guard (`require_permission`) | Client-supplied string at the API boundary |
|---|---|---|---|
| malformed string | `False`, including for super admins | `ValueError` when the route is defined (a programming error, caught at import) | **400** |
| unknown module | `False` (super admin: `True`) | 403 | **400** |
| action not declared by the module | `False` (super admin: `True`) | 403 | **400** |
| well-formed and known, not held | `False` | 403 | 403 |

- **400 versus 403:** a permission string sent *by a client* that is
  malformed or names something the registry does not declare is a bad
  request, not an authorization decision. That gives 400 with a generic
  message. The registry is already readable by any authenticated principal
  (`GET /modules`), so saying "unknown permission" leaks nothing. Error
  messages never repeat the caller's grants.
- A guard written by a developer is not client input. A malformed one fails
  fast when the route is defined. An unknown module or action in a guard
  resolves at request time to 403 for everyone except super admins. This is
  the same as `require_access` on an unregistered module today.
- **Where client strings enter today:** no current endpoint accepts a
  `module:action` string from a request. The only action names that enter
  from a request are the `actions` list of `POST /modules` (super admin
  only), which pydantic validates against the grammar in section 2. A
  violation returns 422, FastAPI's standard request-body validation status,
  the same as every other body field. `resolve_requested_permission()` in
  `api/middleware/permissions.py` is the helper that maps a client-supplied
  string to 400. Future endpoints such as introspection (CAT-197) must use
  it.
- Malformed strings deny even super admins. A malformed string is not a
  permission, and denying it in development, where engineers usually run as
  super admin, brings the bug to the surface before release.

### 7. Storage

Storage stays `(module, access)`. Granting `admin` requires the
`access_level` enum to accept `'admin'`. This needs one migration:
`ALTER TYPE access_level ADD VALUE IF NOT EXISTS 'admin' AFTER 'contributor'`.

- Fresh installs: `docker/supabase/init/23-access-level-admin.sql`.
- Existing databases: `docker/supabase/migrations/add_access_level_admin.sql`,
  applied by hand like `add_module_registry.sql`.

`AFTER 'contributor'` makes the enum's own order match the Python order, so
the SQL helpers `get_effective_permission` and `has_access` (`MAX`/`GREATEST`
over the enum) keep the same max-merge semantics. Until the migration runs, a
write of `admin` fails at the database. No existing data changes.

### 8. Granting `admin`

Who may grant a level does not change. Any principal who can write roles,
groups or service accounts (`user_management` contributor) can grant `admin`,
just as they can grant `contributor` today. No route checks a
`manage`-tier action yet, so `admin` adds no reachable power in this phase.
`user_management` contributors can already add themselves to any group, so
gating direct grants alone would be a false control. The delegation rules
must be decided before the first route checks a `manage` action. That work is
tracked as a separate `issue` ticket.

## Consequences

- New components declare their actions at registration and check them with
  `authorize(user, "component:action")`. This needs no auth-code change, as
  the spec's goal requires.
- The UI permission matrix gains an `admin` column. Per-action grant rows are
  out of scope.
- The TypeScript `AccessLevel` type and every client-side ordering (UI
  `hasAccess`, the reference client in `docs/external-integration/`) learn
  `admin`. Without it, an `admin` grant would sort as unknown and deny
  read access in the browser.
- A later phase can add per-action grant rows, `(module, action)`, beside the
  level rows without changing the string grammar or the check API.
- Only the exact action `manage` is admin-tier. A custom action with
  destructive semantics (`purge`, `grant`, `manage_users`) is contributor-tier
  under the fixed rule. Until the optional per-action tier field exists,
  components must guard such operations with `module:manage`.
- The SQL helper `get_effective_permission` still returns `'contributor'` for
  super admins, matching the reported Python matrix. So SQL
  `has_access(super_admin, m, 'admin')` is false, which fails closed. Nothing
  calls it today. Fix it before any SQL or RLS caller uses the admin level.
- `require_permission` denials are audited with the action's tier, through
  the existing `log_permission_denied(module, required_access)` record. The
  exact permission string is not stored yet.

## Alternatives considered

- **`has_access` calls `authorize` with a canonical action string.** Rejected,
  because it breaks custom-action modules and the `NONE` level (section 5).
- **Registry declares bundle membership per action** (for example
  `{"read": "reader", ...}`). Rejected for now. It changes the JSONB shape
  every consumer reads, and a fixed tier rule covers every module that
  exists. It can be added later as an optional field.
- **`admin` as an alias of `is_super_admin` scoped to a module.** Rejected,
  because super admin is a bypass, while `admin` is a grant that must stay
  subject to the registry and to fail-closed rules.
