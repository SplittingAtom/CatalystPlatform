# Application deploys

Deploying a git ref to an **Application Runtime**, and rolling it back.
A deploy runs in the background: the call that starts it returns at once with
an id, and the status of that id says which step it is on and, when it fails,
why (CAT-390; spec "Foundry for Kaiju Agents", MCP-1, MCP-4 and MCP-7).

Only the application's owner or a super-admin may deploy. An admin of its
Workspace may also roll a shared application back, and members may read its
deploys (without the log tail, which stays with the owner): see
[Who sees and manages a deployment](overview.md#who-sees-and-manages-a-deployment).
One deploy runs per application at a time.

## Start a deploy

```
POST /runtimes/{runtime_id}/deploy      {"ref": "main"}        # branch, tag or sha
POST /runtimes/{runtime_id}/rollback    {"sha": "abc1234"}     # sha optional, see below
```

Both answer **202** in well under a second:

```json
{
  "deploy_id": "5b1f…", "runtime_id": "22b4…", "kind": "deploy", "ref": "main",
  "status": "queued", "step": "queued", "done": false,
  "commit_sha": null, "previous_sha": null, "reason": null, "log_tail": null,
  "created_at": "…", "updated_at": "…", "finished_at": null,
  "status_url": "/runtimes/22b4…/deploys/5b1f…"
}
```

A rollback goes to the recorded commit itself: a branch or tag that has the
same name as its short sha is not followed. Without a `sha` it goes to the last
of the five recorded deploys before the current commit that is not known to have
failed to start.

Refused before anything starts: an unknown runtime or a private one of somebody
else's (404), a shared one the caller may not change (403),
a runtime that is not an application, a deploy already in progress (409, the
message names the running deploy) or a change of owner in progress (409), a ref that is not a valid branch, tag or sha
(400), and for a rollback no previous deploy to go to (409) or a sha outside the last 5
(400).

The portal reaches the same routes through the BFF (`/bff/runtimes/...`), and
the Manage dialog of an application shows the step while a deploy runs and the
reason and log lines when it failed.

## Follow it

```
GET /runtimes/{runtime_id}/deploys/{deploy_id}
```

Poll every 2 to 5 seconds until `done` is true.

| Field | Meaning |
|---|---|
| `status` | `queued`, `running`, `succeeded` or `failed` |
| `step` | The step it is on, or the step it failed at |
| `done` | True for `succeeded` and `failed` |
| `commit_sha` | The commit now checked out; set once the checkout has succeeded |
| `previous_sha` | The commit that was running when the deploy began |
| `reason` | On failure, what went wrong and what state the application is in |
| `log_tail` | On failure, the last 40 lines of the failed step's output (pip, git, or the application's own log) |

`GET /runtimes/{runtime_id}/deploys` returns `deploys` (the last 5 deploys that
landed, newest first, as before) and `latest` (the newest attempt in the shape
above, or null), so a client that lost the id can still find a running or
failed deploy. It also returns `attempts` (the last 20 deploys and rollbacks,
each with the person, `requested_by_name`, and where it came from, see below)
and `created` (the same for the creation of the application; null when that was
before it was recorded).

## Where a deploy came from

Every deploy records its commit, the person and the client; the agent and the
conversation too when the caller gives them (CAT-400). The person is the
authenticated user. A caller describes itself with three optional headers, on
the calls that create, deploy, roll back or promote:

| Header | Limit | Example |
|---|---|---|
| `X-Foundry-Client` | 100 characters | `Kaiju` (default: the product in the `User-Agent`) |
| `X-Foundry-Agent` | 200 characters | the name or id of the agent |
| `X-Foundry-Conversation` | 200 characters | the id of the conversation |

They work on the compute, serving and BFF routes, and the Foundry MCP server
passes them on. **They are what the caller says about itself**: they are stored
cut to their limit, shown as "reported by the caller", and never used to allow
or refuse anything. Everyone who may see the deployment sees them, so do not
put a secret or a conversation's content in them. `connection` is not a claim:
it is how the caller signed in (`session`, `api_key`, `app_key`, or
`mcp:<client id>`).

## Steps

| Step | What happens | If it fails |
|---|---|---|
| `fetch` | `git fetch`, and the ref is resolved to a commit. A branch resolves to its tip on the remote. A rollback fetches nothing. | Nothing changed. The previous version keeps serving. |
| `install` | That commit's `requirements.txt` is read out of git and installed. Skipped when the commit has none. | Nothing was checked out and the pod was not restarted. The previous version keeps serving, and still does after a later restart. `log_tail` holds pip's last lines. |
| `checkout` | The working copy switches to the ref; the deploy is added to the history. | The working copy is unchanged. The previous version keeps serving. |
| `restart` | The pod is rolled. | The new commit is checked out but the old pod keeps serving. Deploy again. |
| `start` | Waits up to 5 minutes for the new pod to be ready, and to stay ready for 10 seconds. | **The previous version is no longer running** (an application has one replica and its volume cannot be shared by two pods). `log_tail` holds the application's last log lines. Fix and deploy again, or roll back. |

The install runs **before** the checkout so that a failed install leaves the
running version whole. Applications started by `foundry-app-run` import from
the venv on their volume (`/home/workspace/.foundry-venv`), so the install goes
there, the same `pip install -r requirements.txt` the pod runs when it starts.
Other applications keep `pip install --target /home/workspace/.packages`.

Limits to know:

- pip resolves and builds every package before it changes the venv, so a
  missing package, a version conflict or a build error changes nothing. A
  failure while pip is copying files (a full volume) can leave the venv partly
  updated.
- `requirements.txt` is installed from the new commit, but a file it includes
  with `-r other.txt` is read from the working copy, which is still the
  previous commit at that point. The pod installs the whole set again when it
  starts.
- A failed start is reported, not undone. Roll back to restore the previous
  version.

## The Git credential of a deploy

Compute reads the project as the application's **owner**, whoever deploys
(CAT-417). For each fetch it mints a `read:repository` token of theirs in
Forgejo (`catalyst-deploy-…`) and deletes it as soon as the fetch ends, also
when that fails. The deploy record names who deployed, as before.

- The token goes to the container over the exec's stdin and to git through a
  credential helper. It is in no file, on no command line, and in no log, event
  or deploy record. For the seconds the fetch takes, code running in the
  container could read it from git's environment. That is why it is the owner's:
  the application already runs with the owner's rights, and the token of a
  super-admin who deploys would show it every repository they can read.
- When the owner can no longer read the project, or has no active Git account,
  the deploy fails and says so. Nothing is changed.
- It is sent only to the project's repository as the Runtime's row names it,
  whatever the clone's remote says.
- After a successful fetch the clone's remote loses the credential the
  application was made with. A new application's clone never gets one. Code in
  an application that runs `git push` or `git pull`, or a person who does so
  there by hand, needs a token of their own; the portal's Commit brings its own.
- AutoML Studio is the exception: its "Save to project" pushes with the
  credential in the clone, so that one stays.
- A rollback uses no token: the commit it goes back to is already there.
- When compute does not have Forgejo's admin credentials, a deploy uses what the
  clone holds, as before CAT-417.
- If compute is killed during a fetch, or Forgejo refuses the deletion, the
  token stays until the next one is minted for that person after a day.

## An application that does not stay up

The first three steps run inside the application's own container. When that
container does not stay up (a first start that failed, a crash loop, a version
that never listens on its port) there is nowhere to run them, so compute takes
the application down (its Deployment goes to 0 replicas) and runs them in a
*deploy pod*, `deploy-<slug>`, that has the application's image and volume and
only sleeps (CAT-415). The deploy pod is then deleted and the application
started as in any deploy. A rollback works the same way.

- The application stays the same Runtime: address, owner, access, volume and
  the credentials it runs with do not change, and none is minted anew. The
  deploy pod gets the admin environment variables (for example a package
  index), not the owner's credentials, and receives no traffic.
- If a step fails, the application is started again as it was.
- "Up" means the container runs and has listened on its port since it started.
  An application that is up is never taken down for `fetch`, `install` or
  `checkout`. One that is still starting is.
- Not possible, and refused with the reason: a stopped application (start it
  first; a start mints the owner's credentials, a deploy does not), and one
  whose container has never run, because the project is still being cloned or
  the image cannot be pulled.
- If compute is killed while the application is down, it stays down. Deploy
  again, or stop and start it.
- `command`, `port` and `health_path` are read from `foundry.yaml` only when
  the application is created. If one of those is wrong, change it with
  `PATCH /runtimes/{id}/settings` and start the application.

## When the compute service restarts mid-deploy

The deploy runs inside the compute pod that accepted it and sends a heartbeat
every 10 seconds. If that pod stops, the deploy is marked `failed` with a
reason that says the compute service restarted (at once on a clean shutdown,
otherwise after 2 minutes without a heartbeat), and the next deploy is no
longer blocked. Check the application, then deploy again: a deploy is safe to
repeat.

## Callers that wait

`{"wait": true}` in the body of either POST holds the call until the commit is
checked out and the restart requested, then answers **200** in the shape these
routes had before deploys ran in the background:

```json
{"deployed": true, "ref": "main", "commit_sha": "abc1234", "history": [...], "deploy_id": "5b1f…"}
```

A failure answers 400 `deploy failed: <reason>` with the last log lines (409
when the application is not running or has no git repo). After 100 seconds the
call stops waiting and answers 202 with the deploy id. The Foundry MCP tools
`deploy_runtime` and `rollback_runtime` use this, because their result carries
the commit. New clients should not: start the deploy and poll.

## Storage

One row per attempt in `compute.compute_app_deploys`
(`docker/supabase/migrations/app_deploys.sql` and `deployments_page.sql`). The last-5 history stays in
`compute_workspaces.annotations->'deploys'`. Code: `services/compute/app_deploys.py`
(the worker) and `services/compute/runtimes.py` (the routes).
