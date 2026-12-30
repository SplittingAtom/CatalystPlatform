# Catalyst Foundry

Catalyst Foundry is the standalone companion product to the Catalyst Data
Lake: git-backed projects with on-demand containers (JupyterLab, code-server,
Marimo, Langflow, n8n, Claude Code) that receive per-user lake credentials at
provision.

**Product URL:** https://foundry.atom.splittingatom.io
(sign-in is shared with the Data Lake via the `.atom.splittingatom.io` session cookie)

Companion hosts: **https://apps.foundry.atom.splittingatom.io** (App Launcher —
a tile wall of every deployed Application) and
**https://serve.foundry.atom.splittingatom.io** (Model Serving endpoints).

| Document | Audience | Contents |
|---|---|---|
| [getting-started.md](getting-started.md) | New users | Workspace → project → container → the embedded view with its git bar, live CPU/RAM meters, and log drawer, in four steps |
| [overview.md](overview.md) | Operators / contributors | Architecture, services, identity flow, instance model, runtime **types** (development/application/agent) + the agent invocation choke point, runtime-image contract, deploy |
| [developer-guide.md](developer-guide.md) | Developers & agents | Working with Catalyst lake data from inside a container: `catalyst_lake`, REST, n8n, **invoking Foundry agents**, packages, commit & push |
| [application-deploys.md](application-deploys.md) | Developers & agents | **Application deploys**: deploy a git ref or roll back; the call returns at once with an id, status shows the step and the reason for a failure, a failed dependency install leaves the previous version serving |
| [model-serving.md](model-serving.md) | Data scientists / operators | **Model Serving**: deploy a trained model as a versioned REST endpoint — sources, the signature + dependency gate, wire format, keys and instance tokens, surge promote & rollback, the inference log |
| [automl.md](automl.md) | Analysts / all users | **AutoML**: no-code model building per project — launch the studio workload, drop a CSV or Excel file, train in-container, save the scoring kit to repo `/models`, one-click deploy to Model Serving |
| [ssh-access.md](ssh-access.md) | All users | **SSH access**: register a public key, connect to a running development Runtime with a terminal or VS Code Remote-SSH, key revocation, troubleshooting |
| [container-builds.md](container-builds.md) | Operators / contributors | **Container builds**: how runtime images are built (import/build/fork → Kaniko Job → registry → version activation), no-context Dockerfile rules, builder-image pinning & refresh runbook |
| [kaiju-git-connection.md](kaiju-git-connection.md) | Operators | **Kaiju git connection**: which API paths `git.` exposes for Kaiju, creating and limiting the bot account and its token, connecting, rotating and revoking |

## In-product How-to guides

Short task-oriented guides are served by the Foundry app itself and are
also fetchable as **raw markdown for agents** working inside containers:

- Human-readable: `https://foundry.atom.splittingatom.io/docs`
- Agent index (plain text): `GET https://foundry.atom.splittingatom.io/docs/raw`
- Single guide (markdown): `GET https://foundry.atom.splittingatom.io/docs/raw/{slug}`

> The legacy in-app "Foundry (Compute) Module" doc that lived at
> `docs/workspaces.md` described the retired Catalyst-UI tab and has been
> removed. The compute engine it documented lives on as the `compute`
> service that powers this product (see [overview.md](overview.md)).
