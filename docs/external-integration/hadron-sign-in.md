# Signing in to Hadron with Catalyst accounts

Hadron, the ticketing system, can let people sign in to its web UI with their Catalyst account (password or
Microsoft). It is a client of Catalyst's authorization server, the one built for
[MCP sign-in](../mcp/sign-in.md): authorization code with PKCE, a public client, no shared secret.

Hadron asks for the `read` scope. It uses its token for one thing: asking
[introspection](auth-introspection.md) who the person is and which groups they are in.

## What you need

- Catalyst's API over https, with sign-in for web applications allowed (User Management → MCP sign-in, or
  `PUT /oauth/admin/settings` with `web_enabled`). It is separate from the switch for the MCP servers.
- Hadron's web address over https. The examples use `https://hadron.example.com` and
  `https://catalyst-api.example.com`.
- A Catalyst super admin, signed in. `$TOKEN` below is their session token.

## 1. The groups

A new install has them. For an existing database:

```bash
psql -U supabase -d supabase < docker/supabase/migrations/add_hadron_groups.sql
```

| Group | Id | In Hadron |
|---|---|---|
| Hadron Administrators | `b0000001-0000-0000-0000-000000000030` | Hadron Admin |
| Hadron Users | `b0000001-0000-0000-0000-000000000031` | Hadron User |

Neither gives any access in Catalyst. If a group of that name existed before, it was left alone; use its id, from
`GET /groups`. Add people to them as to any group, or map a Microsoft app role to one. Put at least one person in
Hadron Administrators.

## 2. Register Hadron

The resource is Hadron's web address with no path and no slash at the end. It must match Hadron's
`HADRON_PUBLIC_URL` character for character. It is not Hadron's MCP address.

```bash
curl -X PUT https://catalyst-api.example.com/oauth/admin/resources/hadron \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"resource": "https://hadron.example.com", "display_name": "Hadron", "scopes": ["read"], "kind": "web"}'

curl -X POST https://catalyst-api.example.com/oauth/admin/clients \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"client_name": "Hadron", "redirect_uris": ["https://hadron.example.com/auth/callback"]}'
```

The second answer holds the `client_id`. It is not a secret. Run it once: each call registers another client.

## 3. Hadron's settings

| Hadron setting | Value |
|---|---|
| `HADRON_AUTH_MODE` | `optional` |
| `HADRON_PUBLIC_URL` | `https://hadron.example.com` |
| `HADRON_CATALYST_URL` | `https://catalyst-api.example.com` |
| `HADRON_CATALYST_CLIENT_ID` | the `client_id` from step 2 |
| `HADRON_ADMIN_GROUP_ID`, `HADRON_USER_GROUP_ID` | the ids from step 1 |
| `HADRON_SESSION_KEY` | the output of `openssl rand -base64 32`, kept in a Secret |

Hadron's README, "Sign-in", has the rest.

## 4. Check it

Open Hadron and choose **Sign in**. The first time, Catalyst asks the person to approve Hadron. A person in neither
group is sent back to a page that says who to ask.

## Taking access away

| To | Do |
|---|---|
| Stop one person | Take them out of both groups, or deactivate them. They are out of Hadron within 60 seconds |
| Stop everybody | Block the client: `POST /oauth/admin/clients/{id}/block`. Its connections end |
| Pause every web application | Turn off **Allow sign-in for web applications**. Connections are kept for when it is turned on again |
