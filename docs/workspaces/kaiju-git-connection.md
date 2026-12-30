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

The admin site (`git-admin.<domain>`) signs you in as yourself from your Catalyst session, so nobody
can sign in there as the bot, or as the server's administrator. The account and its token are made
with Forgejo's own commands on the control-plane node.

1. Create the organization if it does not exist: a Foundry Workspace is a git organization, and the
   person who creates it is its owner.
2. Create the account:

   ```bash
   sudo kubectl exec -n catalyst deploy/forgejo -c forgejo -- \
     forgejo admin user create --username kaiju-<organization> \
     --email kaiju-<organization>@<your-domain> \
     --random-password --random-password-length 40 \
     --must-change-password=false --restricted
   ```

   The printed password is not needed. Without `--must-change-password=false` the bot's API calls are
   refused. `--restricted` keeps it from seeing anything it was not given.
3. As an owner of the organization, open `https://git-admin.<domain>/org/<organization>/teams` and
   create a team `kaiju` with **Write** access to all repositories and, if agents may create
   repositories, **Create repositories** on. Add the bot to it. Do not add it to **Owners**.

## Create the token

Run this in your own terminal: it prints the token.

```bash
sudo kubectl exec -n catalyst deploy/forgejo -c forgejo -- \
  forgejo admin user generate-access-token --username kaiju-<organization> \
  --token-name kaiju-<date> --raw \
  --scopes "read:user,write:organization,write:repository,write:issue"
```

| Scope | Why |
|---|---|
| `read:user` | the bot's own name |
| `write:organization` | the organization and the bot's role, and creating repositories; use `read:organization` if agents may not create them |
| `write:repository` | read and push repositories, open pull requests |
| `write:issue` | comments on pull requests (issues are switched off on this server) |

Do not put the token in a ticket, a file in a repository, or a chat. Paste it straight into Kaiju. A
token made this way has no expiry date, so Kaiju cannot warn you about it.

## Connect in Kaiju

In the Kaiju Workspace: **Settings → Git organizations → Connect a git organization**. Host:
Forgejo, `https://git.<domain>`. Organization: the Foundry organization's name. Access level:
**Read and write**. Paste the token, press **Test**, then **Connect**. The host must be in the
Kaiju Site's egress ceiling (**Safety → Egress ceiling**), marked internal.

Issues are switched off on Foundry's git server (`DISABLED_REPO_UNITS`), so Kaiju's "create issue"
tool fails there. Pull requests and their comments work.

## Rotate or revoke

- **Rotate** at least every 90 days: create a second token as above, then in Kaiju open the
  connection → **Replace credential**. Kaiju tests the new token before it drops the old one. Then
  delete the old token.
- **Revoke at once:** remove the bot from the `kaiju` team. It then has no access to the
  organization, whatever tokens exist. Then remove the connection in Kaiju. Deleting a single token
  takes Forgejo's API with the administrator's credentials; the command line cannot do it.
- **Leaked token:** revoke at once, then check the organization's recent pushes and new
  repositories in `git-admin`.

## Check the route

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/v1/version      # 401 or 200
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/v1/admin/users  # 404
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/user/login          # 404
curl -s -o /dev/null -w '%{http_code}\n' https://git.<domain>/api/swagger         # 404
```
