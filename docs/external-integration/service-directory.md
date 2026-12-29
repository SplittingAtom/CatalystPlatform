# Catalyst Service Directory Contract

**Contract version: 1** · Endpoints: `GET /auth/directory/*` · Introduced by CAT-367

A read-only directory for other products' servers. It answers, when nobody is
signed in: *is this person still active, which groups are they in, and who or
which group has a name like this?*

[Token introspection](auth-introspection.md) answers about a credential you
hold. The directory answers about a person by id, and differs in one way that
matters: **a fault is never an answer.** Introspection reports a fault as
"inactive"; the directory reports it as a `5xx`.

## 1. Caller

A **service account** holding **`directory:read`** (module `directory`, access
level `reader`). Send its key in a header:

```http
X-API-Key: sk_live_…
```

`Authorization: Bearer sk_live_…` is accepted too.

- The permission grants nothing except these three endpoints. The module declares only the action `read`, so `contributor` and `admin` on it give no more than `reader`.
- No seeded role or group has it.
- Super admins may call the directory, as they may call everything.
- A person who holds the permission through a role or group is refused with `403`, and so is a personal key: the directory is for services.
- When authentication is off for the whole platform, the directory is open like every other endpoint.

### 1.1 Setting up an account (operator)

1. Once per installation, apply the migration that registers the permission, **before** rolling out the API image that serves the endpoints. Fresh installs have it already (`docker/supabase/init/27-service-directory.sql`).

   ```bash
   psql -U supabase -d supabase < docker/supabase/migrations/add_service_directory.sql
   ```

   In the cluster, run it as described in [operations.md](../../k3sdocs/operations.md) under *Applying Database Migrations*.
2. Create the account. In the UI: **User Management → Service Accounts → Create**, set **Service Directory** to **Reader** and leave everything else at **None**. Or over the API, signed in with `user_management` at `contributor`:

   ```bash
   curl -s -X POST "$API/service-accounts" -H "Authorization: Bearer $JWT" \
     -H "Content-Type: application/json" \
     -d '{"name": "hadron-directory", "description": "Person status and groups for Hadron",
          "permissions": [{"module": "directory", "access": "reader"}]}'
   ```
3. The answer holds `api_key`, **shown once**. Put it in the consumer's secret store.
4. To replace the key: `POST /service-accounts/{id}/rotate`. To stop the consumer: `POST /service-accounts/{id}/deactivate`, or take the permission away. Both take effect within 30 seconds.

Protect the key like any other Catalyst credential. Some Catalyst endpoints ask only for a valid credential and no particular permission, and they accept this key as they accept every other.

## 2. Endpoints

Every `200` carries `"ver": "1"` and `Cache-Control: no-store`. Fields may be added under version 1, so ignore those you don't know. Removing, renaming or redefining one bumps the version.

A **person** is always this object:

| Field | Type | Meaning |
|---|---|---|
| `id` | string (UUID) | Catalyst user id, the `sub` of token introspection |
| `display_name` | string \| null | `null` when none was ever set |
| `email` | string | |
| `active` | bool | `false` when the person is deactivated |
| `groups` | array | `{id, name}`, by name; always `[]` for a deactivated person |

Service accounts are not people. They are never returned, and their ids are unknown here.

### 2.1 `GET /auth/directory/people/{id}`

```json
{
  "ver": "1",
  "person": {
    "id": "0f8e2c1a-5b3d-4e6f-9a7b-1c2d3e4f5a6b",
    "display_name": "Ada",
    "email": "ada@example.com",
    "active": true,
    "groups": [{"id": "3a1b5c7d-0000-4000-8000-000000000001", "name": "Analysts"}]
  }
}
```

| Status | Meaning |
|---|---|
| `200`, `active: true` | The person can use Catalyst |
| `200`, `active: false` | The person is deactivated |
| `404` | Nobody has this id (deleted, never existed, or not a UUID) |
| `5xx` | **Unknown.** Keep what you knew and ask again |

### 2.2 `GET /auth/directory/people?q=&limit=&cursor=`

Active people whose display name or email contains `q`.

```json
{"ver": "1", "people": [{"id": "…", "display_name": "Ada", "email": "ada@example.com", "active": true, "groups": []}], "next_cursor": null}
```

| Parameter | |
|---|---|
| `q` | Required, 2 to 100 characters. A case-insensitive substring; `%`, `_` and `\` stand for themselves, and spaces count. |
| `limit` | 1 to 50, default 20 |
| `cursor` | The `next_cursor` of the page before, with the same `q`. Opaque. |

Sorted by display name (or email, for a person without one), ignoring case, then by id. `next_cursor` is `null` on the last page.

### 2.3 `GET /auth/directory/groups?q=&limit=&cursor=`

Groups whose name contains `q`; the parameters are those of §2.2.

```json
{"ver": "1", "groups": [{"id": "…", "name": "Analysts"}], "next_cursor": null}
```

Instead of `q`, send `id`, repeated up to 50 times, to get the names of groups you know: `?id=…&id=…`. The groups that exist come back, all on one page (`limit` and `cursor` do not apply); the others are left out.

## 3. Errors

The body is `{"detail": …}`.

| Status | When |
|---|---|
| `401` | No credential, or one that is not valid |
| `403` | A valid credential that may not use the directory |
| `404` | §2.1 only: nobody has this id |
| `422` | A parameter is missing or out of range, `q` and `id` were both sent, or the cursor is not from this search |
| `429` | Over the rate limit; wait `Retry-After` seconds |
| `503` | The directory, or the check of your key, could not reach its database |
| other `5xx` | Any other fault, such as a timeout |

Only `200` and `404` say anything about a person. Never treat another status as "deactivated".

## 4. Freshness

The directory reads the database on every request and caches nothing, so a deactivation or a group change shows on the next request. A cache of your own is the whole delay: keep it at 30 seconds or less. A change to the *caller's* permission or key shows within 30 seconds (`AUTH_RESOLVED_CACHE_TTL`).

## 5. Rate limits

| Budget | Default | Env |
|---|---|---|
| Per service account | 300 / min, 6000 / h | `DIRECTORY_RATE_LIMIT_PER_MINUTE`, `DIRECTORY_RATE_LIMIT_PER_HOUR` |

The platform-wide limiter (`rate_limiting_enabled`) counts these requests as well when it is on, and its budget may be the smaller one.

## 6. Audit

Every answered request is a row in `auth_audit_log`, written in the same transaction as the read: if it cannot be written, the answer is a `503`.

| `event_type` | `details` |
|---|---|
| `directory_person_read` | `person_id`, `found`, `caller_id` |
| `directory_search` | `kind` (`people` or `groups`), `by` (`text` or `id`), `results` (how many), `caller_id` |

`service_account_id` names the caller. The text that was searched for is **not** recorded. It is part of the URL, though, so web server and proxy access logs that keep query strings do hold it.
