# Connecting a Kaiju Workspace to its Foundry git organization

A Kaiju Workspace can be connected to one organization on Foundry's git server (Forgejo). Agents
in that Workspace then create repositories, push source and model files, and open pull requests
there. The agent never sees a credential: Kaiju keeps the token on its server and its egress proxy
adds it to each git request.

This page is for the operator who sets the connection up. The Kaiju side is described in Kaiju's
guide "Git organizations" (`docs/guide/admin/git-organizations.md` in the Kaiju repository).

## What is exposed

`git.<domain>` serves machine traffic only. The web interface and the admin API are not reachable
there; they are on `git-admin.<domain>`, behind sign-in. The route is in
`deploy/forgejo/ingress.yaml`.

| Path on `git.<domain>` | Methods | Used for |
|---|---|---|
| `/{owner}/{repo}.git/...` | any | clone, fetch, push, LFS |
| `/v2/...`, `/api/packages/...` | any | container and package registries |
| `/api/v1/version` | GET, POST | Kaiju checks the server is Forgejo 15.0.0 or later |
| `/api/v1/user` | GET, POST | the bot account's own name |
| `/api/v1/users/{bot}/orgs/{org}/permissions` | GET, POST | the bot's role in the organization |
| `/api/v1/orgs/{org}`, `/api/v1/orgs/{org}/repos` | GET, POST | read the organization, list and create repositories |
| `/api/v1/repositories/{id}` | GET, POST | find a repository after a rename |
| `/api/v1/repos/{org}/{repo}` and under it only `pulls`, `issues`, `branches`, `contents`, `git/trees` | GET, POST | read a repository; branches, files, pull requests and their comments |

Everything else under `/api/v1` answers 404 at the ingress, including `/api/v1/admin`, access
tokens, SSH keys, other users, organization settings, and a repository's webhooks, deploy keys,
collaborators and transfer. Other methods (PUT, PATCH, DELETE) are
refused for the API paths, so a token cannot delete a repository through this host. Forgejo itself
requires a valid token on every call (`REQUIRE_SIGNIN_VIEW = true`).

The ingress cannot tell organizations apart. What keeps a connection inside one organization is the
bot account (a member of that organization only) and Kaiju, which refuses requests for any other
organization.

## Create the bot account

One bot account per connected organization. Never reuse a bot for a second organization, and never
use a person's account or the Foundry service account.

1. Sign in to `git-admin.<domain>` as a Forgejo administrator.
2. **Site administration → User accounts → Create user account.** Name it for the organization,
   for example `kaiju-<organization>`. Give it a long random password and an address you control.
   Leave "administrator" off.
3. Open the organization → **Teams**. Create a team (for example `kaiju`) with **Write** access to
   repositories and, if agents may create repositories, "Create repositories" on. Add the bot to it.
   Do not add the bot to the Owners team.
4. Confirm the bot is in no other organization (its profile lists them).

## Create the token

1. Sign in to `git-admin.<domain>` as the bot.
2. **Settings → Applications → Generate new token.** Name it with the date. Select exactly:

   | Scope | Why |
   |---|---|
   | `read:user` | the bot's own name |
   | `read:organization` | the organization, its repositories and the bot's role |
   | `write:organization` | only if agents may create repositories |
   | `write:repository` | read and push repositories, open pull requests |
   | `write:issue` | comments on pull requests (issues are switched off on this server) |

3. Copy the token once. Do not put it in a ticket, a file in a repository, or a chat. Paste it
   straight into Kaiju.

## Connect in Kaiju

In the Kaiju Workspace: **Settings → Git organizations → Connect a git organization**. Host:
Forgejo, `https://git.<domain>`. Organization: the Foundry organization's name. Access level:
**Read and write**. Paste the token, press **Test**, then **Connect**. The host must be in the
Kaiju Site's egress ceiling.

Issues are switched off on Foundry's git server (`DISABLED_REPO_UNITS`), so Kaiju's "create issue"
tool fails there. Pull requests and their comments work.

## Rotate or revoke

- **Rotate:** create a new token as above, then in Kaiju open the connection → **Replace
  credential**. Kaiju tests the new token before it drops the old one. Then delete the old token
  under the bot's **Settings → Applications**. Rotate at least every 90 days; Kaiju warns from 14
  days before a token's expiry if the token has one.
- **Revoke at once:** delete the token in Forgejo (or disable the bot account under Site
  administration). Git in sandboxes stops on the next request. Then remove the connection in Kaiju.
- **Leaked token:** revoke at once, then check the organization's recent pushes and new
  repositories in `git-admin`.

## Check the route

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/v1/version      # 401 or 200
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/v1/admin/users  # 404
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/user/login          # 404
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/swagger         # 404
```
