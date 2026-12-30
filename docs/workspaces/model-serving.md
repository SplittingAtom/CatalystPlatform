# Model Serving

Deploy a trained model as a versioned REST endpoint from the Project page.
The path from "I just trained this in a notebook" to "something else is
calling it over HTTP" is a wizard, not a build pipeline: no image to build,
no git push required, no YAML.

**Spec:** WS `fb278c86` · **UI:** Models tab inside Workloads → the model page

> Prefer not to write any code at all? The project's [AutoML studio](automl.md)
> trains a model and deploys it here with one click.

---

## The nouns

| Noun | What it is |
|---|---|
| **Model** | The registry entry — a name and slug inside a Project (`{workspace}/{project}/{model}`) |
| **Model Version** | An immutable validated artifact. Versions are numbered `v1`, `v2`, … and kept forever |
| **Model Deployment** | The live thing: one Runtime of type `model` serving one version, with its own endpoint and keys |

One deployment per model. The deployment points at a version; promoting
moves the pointer, it does not create a second endpoint.

> The UI calls these **Deployed Models** / **Model Serving**. The bare noun
> "Models" in Settings belongs to the Model Gateway (the LLM catalog) — a
> different feature.

---

## Deploy a model

Project page → **Workloads** → **Models** tab → **Deploy Model**. The wizard
asks where the artifact comes from:

| Source | Use it when |
|---|---|
| **Upload a file** | The artifact is on your machine |
| **From a running Runtime** | You just trained it in a notebook — browse that Workload's volume and pick the file. No commit needed |
| **From the project repo** | The artifact is committed (LFS is resolved for you) |
| **Forgejo package** | It was published to the workspace package registry |

Then: validate → name, slug, resource profile, auth mode → **Deploy**. In
api-key mode a first key named `default` is minted and **shown once** on the
final step.

### What the artifact must look like

A tarred MLflow model directory, or a bare XGBoost booster (`.ubj`, `.json`,
`.bst`) plus a signature.

Flavors: `xgboost`, `sklearn`, `lightgbm`, and `pyfunc` (fenced — see below).

```python
from mlflow.models import infer_signature
import mlflow.xgboost

signature = infer_signature(X_train, model.predict(X_train))
mlflow.xgboost.save_model(model, "models/my_model", signature=signature)
# then tar it: tar czf models/my_model.tar.gz -C models/my_model .
```

**A signature is mandatory.** It powers request validation, the test console
form, the sample code, and the OpenAPI document, so an unsigned model is
rejected in the wizard with exactly the snippet above — never at runtime.

### The validation gate

Every version — whatever its source — is load-checked inside the real
serving image before it can be deployed:

1. **Static checks** — archive shape, supported flavor, signature present.
2. **Sandbox load** — a short-lived Job loads the model exactly as MLServer
   will. A corrupt artifact fails here with the loader's own error.
3. **pyfunc dependency fence** — a `pyfunc` model deploys only if its
   `requirements.txt` is satisfiable by the baked image. Anything else is
   rejected with the offending packages named (`pandas==1.0.0 (image has
   pandas==2.2.3)`). There are no startup pip installs and no per-model
   images.

A rejected version is kept as a record with its reason; it simply can't be
deployed.

### Register and deploy from a commit, without waiting

The wizard's sources validate inside the request, which can take minutes. A
client with a short call limit (an agent's MCP tool, a script) uses a
**registration** instead: one call that returns an id at once, and one status
to poll.

```bash
# Routes of the serving control plane (in-cluster http://serving:8000; the
# Foundry BFF forwards the same paths under /serving/).
BASE=$SERVING/workspaces/acme/projects/web/models/churn

# Push the file to the project first (models/<slug>/ by convention), then:
curl -s -X POST "$BASE/registrations" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"path": "models/churn/model.tar.gz", "ref": "main"}'
# 202 {"id": "…", "status": "validating", "commit": "a3f1c9…", ...}

curl -s "$BASE/registrations/<id>" -H "Authorization: Bearer $TOKEN"
```

`GET $BASE/registrations` lists the model's recent ones.

| Field | Meaning |
|---|---|
| `path` | The file inside the project repository. Required |
| `ref` | Branch, tag or sha. Default: the default branch |
| `deploy` | Default `true`. `false` registers and validates only |
| `resource_profile` | For a first deployment (`small`, `medium`, `large`). An existing deployment keeps its own |
| `signature` | Sidecar signature, for a bare booster only |
| `access` | `private` or `workspace` (see [Private models](#private-models)). A first deployment is created with it, so a private one is never open to the Workspace, not even while it starts. An existing deployment must already have it: otherwise the request is refused with `409` and nothing is registered. Omitted: a first deployment is `workspace` and an existing one keeps what it has. Not allowed with `deploy: false` |
| `name`, `description` | Used only when the model does not exist yet: it is created with this slug |

The `ref` is resolved to a commit sha when the request arrives, and the file
is read at that sha with the caller's own Forgejo rights. The version records
it (`source_commit`, also in `source_detail`), so a branch that moves
afterwards changes nothing.

| `status` | Means |
|---|---|
| `validating` | Fetching the file, static checks, sandbox load |
| `deploying` | The version is valid; its pod is starting. `deployment` carries the deployment row |
| `healthy` | The version is serving |
| `registered` | Valid and stored; no deploy was asked for |
| `failed` | `message` says why and `failed_step` says where (`validating` or `deploying`) |

- A first registration creates the deployment (api-key mode); later ones
  **promote**, with the same surge and auto-abort as below. A failed promote
  leaves the old version serving.
- With `access`, the deployment is compared with it when the request arrives
  and again when the validation has finished. If it was shared, or made
  private, in between, the version stays registered and valid and the
  registration ends `failed` with that reason. A deployment in public mode
  counts as `public`, which matches neither value.
- A caller connected through MCP sign-in carries a token that lasts about five
  minutes. The deploy uses a temporary key of that person's instead, made by
  this service and revoked when the deploy ends; the connected application
  never sees it. The same applies to `deployment`, `promote` and `rollback`.
- A `failed` registration with `failed_step: validating` carries the
  validation message (signature, flavor, offending packages) or names the
  file that was not found at the commit.
- A registration that was to deploy and ends `failed` publishes
  `serving.deployment.failed`, also when it failed in the validation.
- One registration per model can be in flight; a second gets `409` with the
  id of the first.
- `healthy` is the outcome of this deploy. What the deployment does later is
  the deployment's own status.
- AutoML Studio's deploy key cannot call these routes.

**If the serving service restarts mid-way.** The work runs in the serving
process and is not resumed: the caller's credential lived only there. A
registration that was `validating` is ended as `failed` ("Validation was
interrupted … Register the model again") once its heartbeat has been silent
for 5 minutes, and its version is marked rejected with the same message. One
that was `deploying` follows its deploy record, which the status check below
ends about 8 minutes after the deploy started. Either way the registration
stops blocking the model, and polling it ends.

---

## Calling the endpoint

```
external:    https://serve.foundry.<domain>/{workspace}/{project}/{model}
in-cluster:  http://catalyst-serving.catalyst.svc.cluster.local/{workspace}/{project}/{model}
```

| Path | Purpose |
|---|---|
| `POST /infer` | Inference (add `?proba=true` for class probabilities) |
| `GET /health` | Is this model serving, and which version |
| `GET /docs` | OpenAPI generated from the signature (obeys the auth mode) |
| `POST /v2/...` | Raw Open Inference Protocol V2 passthrough |

### The wire format

**JSON records matched by column name.** The array *is* the batch, and
responses mirror its order:

```bash
curl -s -X POST "$BASE/infer" \
  -H "X-API-Key: csk_..." \
  -H "Content-Type: application/json" \
  -d '[{"pclass": 3, "sex_code": 0, "age": 22.0, "fare": 7.25}]'
```

```json
{"predictions": [0], "model_version": "v1", "request_id": "8fef24fd…"}
```

Malformed input fails with a **400 that names the column** —
`unknown column 'sexcode' in record 0 — expected columns: age, fare, …` —
rather than a shape error from deep inside the model.

This contract is permanent: URLs and the records format won't change under
you once a model is deployed.

---

## Authentication

Every request is authenticated by the serving router. There is no
unauthenticated path unless you deliberately open one.

**API keys (default).** Deployment-scoped, named, `csk_`-prefixed. Shown
exactly once at mint; stored only as a hash. Revoking takes effect in
seconds. Rotation mints the replacement *before* revoking the old key, so
callers never see a gap. Each key carries its own rate limit (default 50
requests/second) — exceeding it returns `429` with `Retry-After`.

**Instance tokens.** Every Foundry Runtime is handed
`CATALYST_SERVING_URL` and `CATALYST_SERVING_TOKEN` at spin-up, so code
running inside the platform calls models without you managing a key:

```python
import os, requests
requests.post(
    f"{os.environ['CATALYST_SERVING_URL']}/acme/churn/risk/infer",
    headers={"X-API-Key": os.environ["CATALYST_SERVING_TOKEN"]},
    json=[{...}],
)
```

These tokens are workspace-scoped, rotate when a Runtime resumes, and are
revoked when it's deleted. Both variable names are reserved — you cannot
shadow them with your own environment variables. A token also carries the
owner of its Runtime, which is what a [private model](#private-models)
checks.

**Public mode** is double-gated: an operator must enable
`serving.allow_public` *and* a workspace admin must confirm it per
deployment. Public deployments carry a persistent badge, and the switch is
audited.

The model pods themselves accept traffic **only from the router** (enforced
by NetworkPolicy), so nothing in the cluster can bypass this.

### Testing a model with your own credential

```
POST /workspaces/{ws}/projects/{project}/models/{slug}/test
     {"records": [{"age": 22.0, "fare": 7.25}], "proba": false}
```

The test console reaches the router through the portal. A client that has only
a person's credential (the Foundry MCP server's `test_model` tool, a script)
uses this route: the serving service checks that the caller can read the
project and relays the records to the router as the test tool, stating who is
testing. `records` holds 1 to 100 records. The status and body are the
router's own, so a wrong column answers `400` and names it, a model that is
not serving answers `503`, and a [private model](#private-models) answers only
its owner (`404` for anyone else, as if it were not deployed). The call is held for at most 30 seconds
(`504` after that) and is logged as `source: test`. AutoML Studio's deploy key
cannot call it.

### Private models

A deployment has an **access** setting that says who can call it:

| Access | Who can call the model |
|---|---|
| `workspace` (default) | A key of this deployment, or the instance token of any Runtime in the Workspace. This is how every deployment behaved before the setting existed. |
| `private` | Only the owner: the person that created the deployment, or the one it was [transferred](overview.md#transferring-to-someone-else) to. |

For a private model the router accepts three credentials and refuses every
other with `403`:

- the **test console**, when the signed-in person using it is the owner;
- the **instance token of a Runtime the owner owns**, so the owner's
  application or notebook can call it, and nobody else's can, in the same
  Workspace or not;
- a **deployment key the owner minted**. A key that another project member
  minted stops working while the model is private and works again when it is
  opened.

The people who use the owner's application are not checked: the application
calls the model with its own token, so a private model behind a shared
application answers for everyone who can open that application.

Choose it when deploying, or change it later:

```bash
# deploy privately
POST /workspaces/{ws}/projects/{project}/models/{slug}/deployment
     {"access": "private"}

# read it, or change it after creation
GET  /workspaces/{ws}/projects/{project}/models/{slug}/deployment/access
PUT  /workspaces/{ws}/projects/{project}/models/{slug}/deployment/access
     {"access": "workspace"}        # or "private"
```

Only the owner, or a platform super-admin, can change it, in either
direction, and needs write access to the project as for any other change.
The change reaches the router within seconds (an event refreshes its
configuration; without the event it is picked up within 30 seconds).

Private and public exclude each other: a private model cannot be made
public, and a public one must go back to API keys before it can be made
private. Each request is refused with `409` and says which step comes first.

The setting also governs who **knows of** the deployment and who manages it
(CAT-399): see
[Who sees and manages a deployment](overview.md#who-sees-and-manages-a-deployment).
A private deployment does not exist for anyone but its owner and super-admins:
the management routes answer `404`, and the model list shows the model as not
deployed. The model's name and versions belong to the project and stay visible
to its readers, and the router still answers `403` to a valid key it refuses.

On a shared deployment, write access to the project is no longer enough to
manage it. Promoting, settings, access, public mode and keys are the owner's;
a Workspace admin can roll back (to a version it served before), transfer and
delete it; a member may still revoke a key they minted. Making a deployment
public therefore takes someone who is both its owner and a Workspace admin, or
a super-admin.

---

## Versions, promotion and rollback

Register a new version against the same model, then **Promote**. Promotion
is a *surge*: the new version's pod starts alongside the old one and traffic
flips only once it reports healthy.

- **Zero downtime** — measured at 240/240 successful requests through a
  promote.
- **Auto-abort** — a version that never becomes healthy (bad artifact, OOM)
  never receives traffic. The old version keeps serving and the deploy
  record is marked Failed.
- **Rollback** — one click returns to the previous version, or pick any
  earlier one. A single version is never deleted; versions go only when the
  whole model is deleted (below).
- **Where a deploy came from** — the history also has the person, the commit of
  the version and the client, agent and conversation the caller reported
  ([the headers](application-deploys.md#where-a-deploy-came-from)). All
  deployments you can see are on the
  [Deployments page](overview.md#the-deployments-page).
- **Deploy history** — every deploy, promote, rollback and abort is kept
  with actor and outcome.

**Status follows the container.** The serving service compares every
deployment with its container every 30 seconds
(`SERVING_RECONCILE_INTERVAL_SECONDS`; `0` turns this off). A deployment whose
container stopped shows **Stopped**, one whose container crashed or no longer
exists shows **Failed**, and it returns to **Healthy** when the container is
ready again. A stopped container can be started; it serves the version it had.
Each change publishes `serving.deployment.status_changed`. Compute
updates container states once a minute, so a change shows within about two
minutes.

A deploy interrupted by a restart of the serving service is ended about 8
minutes after it started: finished if the new container is ready, aborted
otherwise. The container that is not used stays until the next promote or
delete.

**Quota:** `max_model_deployments` per workspace (default 5) counts
*deployments*, not pods, so a surge never trips it.

### Deleting a model

`DELETE /workspaces/{ws}/projects/{project}/models/{model}` removes the model
for good: its versions, their files in the artifact bucket, and the record of
its removed deployments (their keys and deploy history). `serving.model.deleted`
in the Event Hub is what remains.

| Answer | Meaning | What to do |
|---|---|---|
| `204` | Files and rows are gone | Nothing |
| `409` live deployment | The model still has a deployment, in any status | Delete the deployment, then the model |
| `409` container still exists | A container of a removed deployment was not torn down; the message names its Runtime id. The deploy history is the only record of that container, so the model stays until it is gone | Remove that Runtime (or wait if it is terminating), then delete again |
| `502` | Storage refused to remove some files, or the database failed. The model is **not** deleted and still lists; versions whose file is already gone cannot be deployed | Send the same delete again; it removes what is left |
| `503` | The serving service has no artifact storage right now | Retry later |

The files are removed first and the rows only after every file is confirmed
gone, so a model never disappears while its files stay. Repeating a delete is
always safe.

---

## The model page

- **Overview** — status, active version, both endpoint URLs, auth badge,
  promote/rollback/delete, deploy history.
- **Test console** — a form generated from the signature (plus a raw-JSON
  tab). It runs **keyless**: the browser calls the portal, which calls the
  router under a platform test credential, in both auth modes. Shows the
  prediction, latency, model version and request id; "copy as curl" emits
  the *real* external call. These requests are logged as `source: test` and
  attributed to you. On a [private model](#private-models) it works for the
  owner only.
- **Sample code** — curl, Python and JavaScript generated from the signature,
  with an **External / In-cluster** toggle. In-cluster snippets use
  `$CATALYST_SERVING_TOKEN` and carry no key.
- **API reference** — request/response schema from the signature, plus a
  link to the live `/docs`.
- **Keys** — mint, rotate, revoke; last-used is surfaced per key.
- **Versions** — every version with flavor, size, source and validation
  state; promote any valid one.
- **Live metrics** — request rate, p95 latency and error rate.

---

## Observability

**Metrics.** Three named queries — `model_request_rate`, `model_latency`,
`model_error_rate` — reach the page through the platform metrics proxy; the
browser never touches Prometheus, and non-members get a 403. Operators also
get a **Model Serving** Grafana dashboard with per-model traffic plus
router counters (auth failures, 429s by cause, log drops).

**Inference log.** On by default at 100% sampling, written to Iceberg at
`catalyst_serving.logs.inference_log` (partitioned by day and model):

| Column | Notes |
|---|---|
| `request_id`, `ts` | Correlate with the id returned to the caller |
| `workspace`, `project`, `model`, `deployment_id`, `model_version` | What served it |
| `key_id` / `principal` | *Which* credential — never the key itself |
| `source` | `external`, `internal` (in-cluster) or `test` (console) |
| `request_payload`, `response_payload` | Truncated at 32 KB with a `truncated` flag — never dropped |
| `latency_ms`, `status` | |

Query it like any lake table:

```sql
SELECT model_version, source, COUNT(*) AS calls, AVG(latency_ms) AS ms
FROM catalyst_serving.logs.inference_log
WHERE model = 'titanic-survival'
GROUP BY 1, 2;
```

Sampling is tunable per deployment and can be switched off. Retention
defaults to 90 days. **Logging never blocks inference:** if the writer is
unavailable the records are dropped and a counter climbs — the endpoint
keeps serving.

**Events.** `serving.model.registered`, `serving.deployment.status_changed`, `serving.deployment.deployed |
rolled_back | failed`, `serving.key.created | revoked`, and
`serving.artifact.fetched_from_runtime` land on the Event Hub, so a
subscriber can act on them.

---

## How it fits together

```
   browser / SDK / another workload
                │
                ▼
   catalyst-serving-router  ← owns ALL auth, validation, translation,
   (stateless, 2 replicas)     rate limits, request ids, the log writer
                │  (NetworkPolicy: only the router may reach a model pod)
                ▼
   catalyst-mlserver pod    ← one per deployment, Runtime type `model`,
                               pulls its pinned version at startup
                ▲
                │ artifact (version-scoped token — pods hold no S3 keys)
   serving control plane    ← registry, validation, deploy orchestration,
   (services/serving)          keys; sole writer of the MinIO artifact store
```

- **Control plane** (`services/serving`) owns the `serving` Postgres schema
  and is the only writer of artifacts, which is what makes the signature
  rule enforceable — there's no side door into the store.
- **Router** (`services/serving/router`) is stateless and horizontally
  scalable; its config cache is invalidated by `serving.*` events, so key
  revocation and traffic flips take effect immediately.
- **Model pods** are provisioned by compute like any other Runtime, but
  headless: no ingress, no PVC (the artifact is pulled at startup), and
  readiness gated on the engine's own `/v2/health/ready`, so "ready" means
  "the model is loaded".

---

## Operating notes

- **Images.** `catalyst-mlserver` lives in the Forgejo runtime registry
  (`catalyst-containers`); the control plane and router run from the shared
  platform image in the in-cluster registry. Pushing one to the other's
  registry yields `ImagePullBackOff`.
- **Helm.** `serving.enabled`, `serving.router.enabled`,
  `serving.allow_public`, `serving.maxModelDeployments`,
  `serving.logRetentionDays`.
- **Host.** `serve.foundry.<domain>` is two labels deep, so it has its own
  cert-manager Certificate — the platform wildcard covers single-label hosts
  only. (DNS wildcards *do* span labels, so no DNS change is needed.)
- **Schema.** The `serving` schema is created at service startup (including
  `serving.registrations` and `model_versions.source_commit`, CAT-392);
  `model` was added to the `runtime_type` enum and `serving_token_id` to
  `compute_workspaces` by hand-applied migrations in
  `docker/supabase/migrations/`. The `access` and `owner_id` columns of
  `serving.deployments` (private models) are added at service startup too;
  `serving_private_models.sql` holds the same statements for applying them
  ahead of a rollout.
  At startup the service also replaces the
  two foreign keys from `deployments` and `deploy_history` to
  `model_versions` with `ON DELETE SET NULL` ones, once (CAT-411).
- **Leftover model files.** Model deletions before CAT-405 removed the rows
  but left the files. List prefixes in the artifact bucket that no model row
  accounts for (read-only; it deletes nothing):
  `sudo kubectl exec deployment/serving -n catalyst -- python -m services.serving.orphan_artifacts`

### When something's wrong

| Symptom | Look at |
|---|---|
| Upload rejected | The message names the cause — signature, flavor, or offending packages |
| Deploy goes Failed | `status_message` on the deployment carries compute's fault (`ImagePullBackOff`, crash, deadline) |
| Promote aborted | Expected for a bad version — the old one is still serving; check the deploy history row |
| `401` from the endpoint | Key revoked, wrong deployment's key, or missing `X-API-Key` |
| `403` "this model is private" | The credential is valid but is not the owner's: see [Private models](#private-models). From an application, check that the application's owner is the model's owner |
| `429` | Per-key rate limit; back off using `Retry-After` |
| `503` | The deployment isn't healthy right now — check the model page. `Stopped`: promote a version to deploy it again |
| Model delete answers `502` | Serving log line `model delete stopped, files left under …` lists each key and the storage error; repeat the delete once storage is fixed |
| No rows in the log | The writer drops rather than blocks; check the drop counter on the router |

---

## Not in v1

Traffic splitting / canary / shadow · multi-model pods · per-model images or
arbitrary pyfunc dependencies · GPU and LLM hosting (that's the Model
Gateway) · drift-detection jobs (the inference log is the substrate) ·
feature-store lookup at inference · batch and async scoring · HA replicas ·
per-model hibernation.

---

## A worked example

`showcase/getting-started/titanic-survival` is a live demo built entirely
through the product: a Titanic survival classifier trained in a JupyterLab
Workload (`notebooks/titanic-survival.ipynb`, ~0.80 accuracy / 0.81 AUC),
deployed from that Workload's volume, and consumed by the
`apps/titanic-web/` Flask app — which is itself an Application Workload
calling the model with its injected instance token, holding no key.
