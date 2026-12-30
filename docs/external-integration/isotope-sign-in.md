# Catalyst as the identity source for Isotope

Isotope, the database product, has no users of its own. People sign in to its console with their Catalyst account
(password or Microsoft), and its roles come from Catalyst groups. It is a client of Catalyst's authorization server,
the one built for [MCP sign-in](../mcp/sign-in.md): authorization code with PKCE, a public client, no shared secret.

It uses three things from Catalyst: sign-in, [introspection](auth-introspection.md) on every request, and the
[directory](service-directory.md) to check on a person when they are not there.

## What you need

- Catalyst's API over https, with sign-in for web applications allowed (User Management → MCP sign-in, or
  `PUT /oauth/admin/settings` with `web_enabled`).
- Isotope's web address over https. The examples use `https://isotope.example.com` and
  `https://catalyst-api.example.com`.
- A Catalyst super admin, signed in. `$TOKEN` below is their session token.

## 1. The groups

A new install has them. For an existing database:

```bash
psql -U supabase -d supabase < docker/supabase/migrations/add_isotope_groups.sql
```

| Group | In Isotope |
|---|---|
| Isotope Administrators | Platform administrator, for the whole installation |
| Isotope Owners | Project owner of the default project |
| Isotope Members | Member of the default project |
| Isotope Viewers | Viewer of the default project |

- **Do not rename them.** Isotope finds them by name. After a rename their members lose their role in Isotope.
- None gives any access in Catalyst.
- If a group of that name existed before, it was left alone with its members, and Isotope uses it. Check who is in it.
- Only members of "Isotope Administrators" administer Isotope. A Catalyst super admin has to be in the group too.
- Whoever may manage groups in Catalyst can therefore make anybody, themselves included, an administrator of Isotope.

Put at least one person in Isotope Administrators. To fill a group from Microsoft Entra, map an app role to it
([Entra setup](../sso-entra-setup.md)). No mapping is made for you.

## 2. Register Isotope

The resource is Isotope's web address with no path and no slash at the end, character for character as Isotope is
configured with it.

```bash
curl -X PUT https://catalyst-api.example.com/oauth/admin/resources/isotope \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"resource": "https://isotope.example.com", "display_name": "Isotope", "scopes": ["read", "write"], "kind": "web"}'

curl -X POST https://catalyst-api.example.com/oauth/admin/clients \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"client_name": "Isotope", "redirect_uris": ["https://isotope.example.com/auth/callback"]}'
```

The second answer holds the `client_id`, which is not a secret. Run it once: each call registers another client.
The return address must be the one Isotope's console uses, exactly; any other is refused. The path shown is an
example until the console exists (ISO-36): check it against Isotope's own documentation.

The console itself asks for `read` only. `write` is offered for other applications, such as an agent, that a person
allows to make changes in Isotope for them.

Everything issued for this address, agents' connections included, follows the switch for web applications.

## 3. The directory account

Isotope acts for people who are not there, for example through an access token it issued. It asks the directory whether
the person is still active and which groups they are in. Create a service account for it as in
[the directory contract](service-directory.md#11-setting-up-an-account-operator), named `isotope-directory`, with
**Service Directory** at **Reader** and nothing else.

The account is for the directory only. Introspection needs no permission: Isotope sends the person's own credential.

## 4. What to give Isotope

| Isotope needs | Value |
|---|---|
| Catalyst's address | `https://catalyst-api.example.com` |
| Its own address | the `resource` from step 2 |
| The console's client id | the `client_id` from step 2 |
| The directory key | the key from step 3, kept in a Secret |

## Taking access away

| To | Do |
|---|---|
| Stop one person | Take them out of the Isotope groups, or deactivate them |
| Stop everybody | Block the client: `POST /oauth/admin/clients/{id}/block`. Its connections end; personal API keys still work |
| Pause every web application | Turn off **Allow sign-in for web applications**. Connections are kept for when it is turned on again |

Isotope sees a sign-in or group change within 25 seconds, the life of its cache. For a personal API key add the 30
seconds that Catalyst keeps an answer.
