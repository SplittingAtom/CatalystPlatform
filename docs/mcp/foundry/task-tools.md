# Foundry MCP: the task tools

Eight tools that take a model and a web application from a project to a working
URL, and manage them afterwards, without a Runtime id, a port or a subdomain
(CAT-393; spec "Foundry for Kaiju Agents", section 4.3). They sit beside the
Runtime tools (`create_runtime`, `deploy_runtime`, …), which stay for
specialists.

| Tool | Does | Changes something | Marked destructive |
|---|---|---|---|
| `deploy_model` | Registers a model file from a project commit, validates it and deploys it privately | yes | no |
| `test_model` | Sends sample records to a deployed model and returns its predictions | no (the call is logged) | no |
| `deploy_app` | Creates a private application from a project, or deploys a commit to it | yes | no |
| `get_deployment` | State, step, URL, health and the reason for a failure, for either kind | no (read-only) | no |
| `rollback_deployment` | Returns a private model or application to an earlier version | yes | no |
| `share_deployment` | Changes who can use it | yes | **yes** |
| `release_update` | Deploys to, or rolls back, something already shared | yes | **yes** |
| `delete_deployment` | Removes it | yes | **yes** |

`get_deployment` is listed even when `MCP_FOUNDRY_ENABLE_MUTATIONS` is `false`;
the other seven are not.

## Naming a deployment

Every tool takes `workspace_ref`, `project_ref` and `name`. The five that work on
either kind also take `kind`: `model` or `app`.

- A **model** is the model registered under `name` in the project (lower case
  letters, digits and `-`, starting with a letter, at most 63).
- An **application** is the application Runtime named
  `<workspace>-<project>--<name>`, which is the name the portal's Project page
  gives a Runtime with that label (`name`: at most 31 characters). An
  application created with `create_runtime` and `label=<name>` is therefore the
  same one.

## Nothing waits

Kaiju ends an MCP call after 55 seconds, so no tool holds a call for a long
operation. A tool that starts one returns at once with `operation` and `next`:

```json
{
  "workspace_ref": "acme", "project_ref": "taxi", "kind": "model", "name": "trips",
  "exists": false, "state": "deploying", "access": "private", "shared": false,
  "operation": {"id": "5b1f…", "action": "deploy", "status": "running", "done": false,
                "step": "validating", "commit": "a3f1c9…"},
  "next": "Call get_deployment with workspace_ref=acme, project_ref=taxi, kind=model, name=trips and operation_id=5b1f… every 10 seconds until operation.done is true. …"
}
```

The agent then polls `get_deployment`. It answers in the same shape:

| Field | Meaning |
|---|---|
| `exists` | A deployment exists under this name |
| `state` | `none`, `deploying`, `running`, `failed` or `stopped` |
| `access`, `shared`, `access_meaning` | Who can use it, and whether that is anyone but the owner |
| `url` | Where it is served. A model takes `POST <url>/infer` |
| `endpoint_path` | Model only: what an application appends to `CATALYST_SERVING_URL` |
| `health` | The upstream's own word (`healthy`, `ok`, `crashed`, …) |
| `serving` | What is live now: a model version (`v2`) or an application's commit |
| `reason` | Why the deployment is failed or stopped |
| `runtime_id` | App only: the Runtime behind it, for `get_runtime_logs` and the other Runtime tools |
| `operation` | The operation asked for with `operation_id`, or the latest one |
| `next` | What to call now |

`operation` carries `action` (`create`, `deploy` or `rollback`), `status`
(`running`, `succeeded`, `failed`), `done`, `step` and, when it failed, `reason`
and `log_tail`. A failed operation does not mean a failed deployment: a model
version that fails validation, or an application whose dependency install fails,
leaves the version that was serving in place, and `state` stays `running`.

| Kind | Steps |
|---|---|
| model | `validating` (fetch at the commit, static checks, sandbox load), `starting` (the new version's pod) |
| app | `queued`, `fetch`, `install`, `checkout`, `restart`, `start` (see [application deploys](../../workspaces/application-deploys.md)); a first start has the one step `start` |

For a model without `operation_id`, the latest operation is its newest
registration, unless a rollback or promote was started after that registration
ended; then it is that one.

## Private first, and separate tools for shared things

Decision D4: agents deploy privately without asking. Decision D6: updating
something already shared needs approval. Kaiju decides approvals by tool, so the
two are different tools (MCP-2).

- `deploy_model` sends `"access": "private"` in the registration. The serving
  service creates the deployment with it in the statement that inserts the row,
  so a new model is never open to its Workspace, not even while it starts. A
  private model answers only its owner: through `test_model`, and from
  applications and notebooks the owner owns.
- `deploy_app` sends `"access_tier": "private"` in the request that creates the
  application.
- `deploy_model`, `deploy_app` and `rollback_deployment` read the target first.
  If it is not private (a model whose access is `workspace` or that is public; an
  application whose tier is anything but `private`), they send nothing and
  answer with the access, what it means and the tool to use: `release_update`.
  The serving service checks the same thing again when the registration arrives
  and once more before the deploy starts, so a model shared in between is not
  updated either.
- `release_update` is the mirror: it refuses a private target and names the
  private tool.

## Sharing and deleting

`share_deployment` takes `access`:

| `access` | Model | Application |
|---|---|---|
| `private` | Only the owner | Only the owner |
| `workspace` | Any application or notebook in the Workspace, and holders of its keys | Members of the Workspace |
| `authenticated` | not offered | Anyone with a Catalyst login |
| `public` | not offered here (a Workspace admin sets it in the portal) | Anyone on the internet; a Workspace admin, where the platform allows it |

Only the owner (or a platform super-admin) may change it, in either direction.
The answer gives the previous and the new access and what the new one means.

`delete_deployment` sends nothing without `confirm=true`; the refusal says what
would be removed and who uses it. For an application it deletes the Runtime: its
volume and its URL. For a model it deletes the deployment (endpoint and keys)
and then the model with every version and their stored files. If storage could
not remove every file, the answer says the endpoint is gone and the files are
not, and to call the tool again: repeating it is safe. Code and model files in
the project's repository are never touched.

All three carry `destructiveHint: true`, as `delete_runtime` and `stop_runtime`
do, so a client's policy can ask for or refuse them.

## Failures

A refusal by Foundry comes back as an error result in plain words: what was
refused, the status, the upstream's own message, and what to do next. For
example:

```
Deploying Model trips in acme/taxi was refused (status 404): 'feature/x' was not found in acme/taxi. Check that the branch, tag or commit exists and was pushed to the project, then call the tool again.
```

Messages and log lines are cleaned before they are shown: control characters
are removed, secrets are scrubbed, and addresses that only exist inside the
cluster are replaced by `[address removed]`. Public addresses (a package index,
a Git host) stay, because they explain the failure.

Bad arguments are refused before anything is sent (JSON-RPC `-32602`).

## Who may do what

The server decides nothing. Each call goes upstream with the caller's own
credential, to compute for applications and to the Model Serving control plane
for models, and their answer stands:

- A person who is not a member of the Workspace is refused by compute's
  membership check; a person who cannot read the project is refused by serving.
- Deploying a model needs write access to the project, and once the model has
  a deployment only its owner deploys to it.
- Deploying to an application and changing who can use an application or a
  model is its owner's (or a super-admin's) alone.
- Rolling back or deleting a shared one is also a Workspace admin's.
- Somebody else's private deployment is reported as not found.
  ([The whole table](../../workspaces/overview.md#who-sees-and-manages-a-deployment))

The mutating tools share the mutation limits of the other tools (by default 2
at a time and 10 a minute per caller, per pod). A call that is refused before
anything is sent spends none, and neither does `get_deployment`.

## The order for an agent

The "Deploy to Foundry" skill ([skills/deploy-to-foundry](../../../skills/deploy-to-foundry/SKILL.md))
teaches an agent this order in full, with Flask and Django templates, a training
script pinned to the serving image and the limits to tell a person about.

1. Push the model file to the project with git, under `models/<name>/`
   (`model.tar.gz`: an MLflow model directory with a signature).
2. `deploy_model` → poll `get_deployment` (`kind=model`) → `test_model`.
3. Push the application's code, with a `foundry.yaml` that says how it starts.
4. `deploy_app` → poll `get_deployment` (`kind=app`); `url` is where it serves.
   The application calls the model at
   `$CATALYST_SERVING_URL/<workspace>/<project>/<name>/infer` with the header
   `X-API-Key: $CATALYST_SERVING_TOKEN`; both are set in every Runtime.
5. Later commits: `deploy_model` / `deploy_app` again.
6. When the person asks: `share_deployment`. After that, `release_update`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `MCP_FOUNDRY_SERVING_BASE_URL` | `http://serving:8000` | The Model Serving control plane the model tools call. A host only: no path, query or credentials |
| `MCP_FOUNDRY_SERVING_PUBLIC_URL` | `https://serve.foundry.atom.splittingatom.io` | The public base of model endpoints, for `url`. https, host only |

`/readyz` still checks compute only: with serving down the application tools
keep working and the model tools answer with an error.

## Code

`mcp/internal/foundrytools/tasks.go` (the tools, their arguments and the shared
rules), `tasks_model.go`, `tasks_app.go`, `descriptions_tasks.go`; tests in
`tasks_test.go`. The serving routes they add or extend are in
[model-serving.md](../../workspaces/model-serving.md): `access` on a
registration, and `POST .../models/{slug}/test`.
