# User Service Foundations run — operating brief

> Durable re-read target for the unattended `usf-builder` run (spec `d45900dd`,
> tickets CAT-195..198). Copied verbatim from the owner's brief on 2026-10-13.
> Live state lives in [`RUN-LEDGER.md`](RUN-LEDGER.md) — read that first on resume.
>
> Note: the spec ID `d45900dd` must be expanded to the full UUID
> `d45900dd-24f2-42e1-b617-9b97269b94e2` for `GET $BASE/specs/...` (the short
> form returns `400 invalid spec ID`).

## Role & objective

You are a coding agent working in the **CatalystPlatform repo** (`~/Documents/Code/CatalystPlatform` — FastAPI `api/` + `core/` + `models/`, Rust Flight server `rust-flight/`, UI `ui/`, schema `docker/supabase/init/`). Make the user service extensible and consumable from any language:

- **B / CAT-195** — a `module:action` permission vocabulary and `authorize(user, "catalog:write")`, with `reader`/`contributor`/`admin` as named action bundles;
- **C / CAT-196** — an `IdentityProvider` seam over Supabase (decoupling, not replacement);
- **D / CAT-197** — `POST /auth/introspect` (RFC 7662-shaped), a versioned contract doc, and the Python + Rust Flight paths migrated onto it;
- **E / CAT-198** — identity events on the Event Hub via a new `core/auth_events.py`.

**Execution order is fixed by the owner:**

```
Phase 1 (parallel):   CAT-195 (B)  ║  CAT-196 (C)
                              ↓ integration gate ↓
Phase 2 (sequential): CAT-197 (D)  →  CAT-198 (E)
```

You are done when all four tickets are `in_review` with green gates, the branch is pushed, and the run ledger records the final state.

## Operating loop (Hadron `catalyst` + ledger)

- **Session start:** `GET $BASE/ignite?agent=usf-builder`. `BASE=https://hadron.atom.splittingatom.io/api/v1/projects/catalyst`, auth header `X-API-Key` (key in your environment; if a 401 appears, try `Authorization: Bearer` before assuming rotation). Use curl for every Hadron call. Display IDs (`CAT-195`) work anywhere a UUID does. Responses are `{"data": …}`.
- **First session only:** copy this brief into the repo at `docs/auth/PROMPT.md` (your durable re-read target), create `docs/auth/RUN-LEDGER.md`, and read the full spec: `GET $BASE/specs/d45900dd`.
- **Promotion (owner-authorized for these four tickets only):** all four start in `backlog`. Transition CAT-195 and CAT-196 to `ready` at the start (`POST $BASE/tickets/CAT-N/transition {"status":"ready"}`). Promote CAT-197 only after the Phase 1 integration gate passes; promote CAT-198 only after CAT-197 is complete.
- **Per ticket:** claim (`POST .../claim {"agent_id":"usf-builder","agent_provider":"anthropic"}`) → `log`/`notes`/`criteria/ac-N {"passed":true}` as you go → `complete {"summary","commit_sha","verification"}` → `POST .../cost` (numbers, not strings). Completion lands `in_review` — that is the correct end state; a human moves it to done.
- **Issue protocol:** a bug, blocker, or spec gap you find → file a ticket (labels `user-service-foundations` + `issue`, `spec_id: d45900dd`, `Idempotency-Key` header, search first with `GET $BASE/tickets/search?q=…`). Fix it now if it blocks the current gate. Never silently work around a defect.
- **Ledger:** `docs/auth/RUN-LEDGER.md` holds the current phase, tickets in flight (and which worktree), last commit per branch, gate status, open issues, and decisions taken unattended. Before every `/clear` or session end: update the ledger → commit/push → `POST .../notes` checkpoint. On resume: ledger → ignite → continue.
- Durable gotchas → `POST $BASE/memories {"body": "…"}`.
- **DO-NOT-TOUCH:** every other CAT ticket, including other `auth`-labelled backlog tickets and CAT-81 (deliberately parked).

## Branching & parallelism

The tickets are grounded at **`c4775c8` on `feat/catalyst-agents`**. That commit is **not in `main`**: the module registry (`3e256b3`) and the `Authorization: Bearer pk_live_/sk_live_` change both live only on that branch. So:

1. Create the integration branch **`feat/user-service-foundations`** from `feat/catalyst-agents@c4775c8`. Do not commit to `feat/catalyst-agents` itself, because the Catalyst Agents run owns it (`docs/agents/RUN-LEDGER.md`).
2. **Phase 1 runs as two concurrent subagents, each in its own git worktree:**
   - `../CatalystPlatform-usf-b` on branch `usf/b-vocabulary` → CAT-195
   - `../CatalystPlatform-usf-c` on branch `usf/c-identity` → CAT-196

   Launch both in a single message so they actually run in parallel. You, the coordinator, own Hadron promotion, the ledger, and the merge. Each subagent claims, reports on, and completes its own ticket. Keep subagent reports to about 150 words and put detail on the ticket notes.
3. **File ownership:** this prevents the two streams from colliding.

   | Stream | Owns |
   |---|---|
   | B | `core/permissions.py`, `core/module_registry.py`, `api/middleware/permissions.py`, `AccessLevel`/`PermissionMatrix` in `models/auth.py`, `ui/src/app/user-management/**`, the ADR |
   | C | new `core/identity/**`, `core/supabase_client.py`, `api/middleware/auth.py`, `api/routes/auth.py`, `sync_from_supabase` in `core/auth_repository.py` |

   If a stream needs to change a file the other owns, it records the need in the ledger and makes the smallest additive change. `models/auth.py` and the shared test fixtures are the likely overlap points.
4. **Integration:** merge B first, then rebase C onto it and merge. Then run the Phase 1 gate on `feat/user-service-foundations`. Phase 2 (D then E) runs on the integration branch directly, one ticket at a time, with no subagent fan-out.
5. Push branches as you go. Don't open a PR to `main` or deploy to the cluster — Chris decides how this lands relative to `feat/catalyst-agents`.

## Ground truth (verified 2026-10-13 against `c4775c8` — re-verify cited files if HEAD moved)

**Already there, build on it:**
- `public.modules.actions` exists as JSONB, defaulting to `["read","write","manage"]` (`docker/supabase/init/19-module-registry.sql:31`). `core/module_registry.py` already reads and writes `actions` as a tuple (`DEFAULT_ACTIONS`). B is about vocabulary and a mapping layer; **there is no new migration unless the ADR demands one**.
- `core/permissions.py` has `calculate_effective_permissions`, `has_access(user, module, required)`, `can_read`/`can_write` and `get_accessible_modules`. `authorize()` goes here, and `has_access` becomes a shim over it **with zero behaviour change for existing levels**. The ~66 `require_access(module, level)` call sites must not need editing.
- `api/middleware/auth.py` calls Supabase directly (`get_supabase_client()` at ~:613 and ~:767, `validate_token_sync`) and calls `auth_repo.sync_from_supabase(...)` at ~:674. `api/routes/auth.py:15` imports the Supabase client. These are C's seams.
- The middleware has **two caches**: a token-keyed resolved-auth cache and a `supabase_id`-keyed user cache (~:364–:710). C must preserve both and their invalidation (`tests/unit/test_auth_cache.py`, `test_auth_user_cache.py`). D's introspection cache must not create a third cache with different invalidation semantics in the same process.
- **Events:** `core/event_publishers.py:286 publish_auth_event(...)` already publishes to the `events:auth` stream via `_safe_publish`. `api/routes/users.py` calls it for `user.created` (~:129), `user.password_reset` (~:293) and `user.deleted` (~:353). The ticket's "no `core/auth_events.py` exists" is correct, but **E consolidates onto and extends `publish_auth_event`** rather than adding a parallel publisher. `models/auth.py:55 AuditEventType` is the event vocabulary to map from.
- **Rust Flight auth** (`rust-flight/src/flight/auth.rs`) validates HS256 JWTs locally with the shared secret. It has no API-key path. Before planning the AC-4 fallback in CAT-197, find what the ticket calls the "direct-DB path" (check `rust-flight/src/groups/` and `flight/server.rs`). Whatever validation and permission resolution exists today is what stays behind the fallback flag for one release.
- `api/services/flight_auth.py` is the Python duplicate that D replaces.
- **API keys** arrive as `X-API-Key` *or* `Authorization: Bearer pk_live_/sk_live_` (`c4775c8`). Introspection must accept both forms.
- `tests/unit/test_mcp_oauth.py` exists. MCP OAuth is the planned future consumer of introspection, so keep the response shape extensible (a `token_type` field is enough). Don't build an OAuth provider; that is a spec non-goal.
- **No `docs/adr/` directory exists.** Create `docs/adr/0001-permission-vocabulary.md` for B's ADR.

## Ticket briefs

### CAT-195 — B: `module:action` vocabulary + `authorize()` (Phase 1, stream B)

1. **ADR first, committed before any implementation code.** It decides:
   - the action set per module;
   - the bundles: `reader → {read}`, `contributor → {read, write}`, `admin → {read, write, manage}`, or a justified alternative;
   - how the `admin` level relates to `is_super_admin` (they are not the same thing — super admin bypasses everything);
   - the string grammar (`module:action`), and what happens for unknown modules or actions: fail closed, with a 4xx at the API boundary.
2. Registry entries declare their actions, and the bundles resolve from them.
3. Add `authorize(user, "module:action") -> bool` in `core/permissions.py`, with unit tests for every bundle, unknown action, unknown module, super admin, and the group-role/override max-merge.
4. Make `has_access()` delegate to `authorize()`. Prove there is no behaviour change by running the **existing** `test_permissions*.py` suites unmodified.
5. The `admin` level appears in `permission-matrix.tsx`. Add a snapshot test against the seeded 10-module list. Per-action grant rows are out of scope.

### CAT-196 — C: `IdentityProvider` abstraction (Phase 1, stream C)

1. In `core/identity/`:
   - `provider.py` holds the interface: `validate_token`, `get_user`, `create_user`, `set_password`, `delete_user`, plus webhook verification;
   - `supabase_provider.py` absorbs `core/supabase_client.py`;
   - add a factory selected by config, defaulting to `supabase`.
2. `api/middleware/auth.py` and `api/routes/auth.py` call only the provider, with **no Supabase imports left in either file**. Enforce this with a test that greps or imports.
3. `sync_from_supabase` → `sync_external_identity`. The DB column `supabase_id` stays; renaming it is out of scope.
4. Existing auth unit and integration tests pass **unchanged**. Add new tests for each provider method, using a fake provider to prove the seam actually works.

### Phase 1 integration gate (before promoting CAT-197)

- B and C are merged into `feat/user-service-foundations`.
- The full Python suite is green: `tests/unit`, `tests/integration`, and the hermetic `tests/conformance/` (it runs in CI via `.github/workflows/tests.yml`).
- The UI tests are green.
- The ledger and ticket notes record the merge SHA. Only then promote and start CAT-197.

### CAT-197 — D: `POST /auth/introspect` + Flight migration (Phase 2, first)

1. **The endpoint**, built on C's provider and B's resolution:
   - accepts a JWT, `sk_live_` or `pk_live_` credential, in either header form or as an RFC 7662 form/JSON `token` param;
   - returns `active`, principal (`sub`, type user or service account, email), `is_super_admin`, effective permissions, `exp`, `token_type`, and the contract `ver`;
   - returns `{"active": false}` and **nothing else** for expired, revoked, malformed or unknown credentials.
2. **Lock the endpoint down:**
   - the caller authenticates (e.g. an internal service credential, or any valid credential introspecting itself — the ADR or contract decides and records it);
   - it is rate-limited like login;
   - it never leaks why a token is inactive.
3. **Contract doc:** `docs/external-integration/auth-introspection.md`, versioned. It covers JWT claims, the request and response, error semantics and cache guidance. Link it from `CATALYST_API_GUIDE.md`.
4. **`api/services/flight_auth.py`:** delete the duplicated logic and use introspection with a 30–60 s TTL cache. Revocation latency equals the TTL; state that explicitly in the contract.
5. **Rust Flight server:** call introspection, with an equivalent bounded cache. The existing path stays behind a config flag (default: introspection) for one release, and the flag is documented.
6. **Tests:** active and inactive cases for all three credential types and both header forms, an expired JWT, a revoked key, a cache hit, a cache expiry, and Rust unit tests (`cargo test`) for the client and the fallback flag.

### CAT-198 — E: identity events on the Event Hub (Phase 2, second)

1. `core/auth_events.py` is the single place that maps `AuditEventType` to an Event Hub event after each auth audit-log write. It covers:
   - user created, deactivated and deleted;
   - API key and personal key revoked;
   - permission changed and group role assigned or removed;
   - user and IdP group sync.
2. It is fire-and-forget. A publish failure **never** fails the request; it is logged and counted in a metric (follow the existing metrics pattern).
3. Move the three existing `api/routes/users.py` publishes onto the new module, so no direct `publish_auth_event` calls remain in routes.
4. **AC-4:** prove the events reach `catalyst.system.events` and are queryable via `query_event_log`. First confirm that the firehose sinks `events:auth`, since it may only sink some streams. If it doesn't, that is an `issue` ticket and you fix it. Verify against a running local stack if you can. If live verification needs the cluster, record exactly what was and wasn't verified on the ticket, and leave the cluster check for Chris.

## Engineering rules

- TDD: write the failing test first, then the implementation. Extend `tests/unit` and `tests/integration` — this is the best-tested code in the repo, so keep it that way.
- Immutable patterns (the registry already returns immutable values), small functions, no hardcoded module lists anywhere new.
- **Fail closed** on every auth path. Any ambiguity in `authorize()` or introspection resolves to deny.
- Run a security review of each ticket's diff (secrets, timing-safe comparisons, information leakage in errors, rate limiting) before completing it. Fix every CRITICAL and HIGH finding.
- One commit series per ticket, conventional commits (`feat(auth): …`), with the ticket ID in the body.

## Unattended decision rules

- Never stop to ask for approval inside this scope. Take the lowest-risk reversible choice, and log it in the ledger under `Decisions taken unattended` and on the ticket.
- Hard blocker → log it, file an `issue` ticket, and move to whatever is unblocked. But **never start CAT-197 before the Phase 1 gate, and never start CAT-198 before CAT-197 completes** — the owner set this order.
- If a spec decision turns out to be wrong in code (e.g. the ADR's bundles break an existing role), stop that ticket, write the evidence on it, and set it `blocked`. Don't redesign the spec silently.
