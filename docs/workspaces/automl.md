# AutoML — build and deploy models without writing code

AutoML gives every Foundry project a point-and-click path from raw data to a
live prediction endpoint. It is built for analysts: plain-English copy, no
ML jargon, sensible defaults — but everything it produces (artifacts, metrics,
the endpoint) is the same first-class platform machinery a data scientist
would use by hand.

Everything stays inside the project:

```
CSV drag-and-drop ──┐
                    ├─► AutoML Studio (an Application Workload in the project)
Feature Store ──────┘         │ trains XGBoost models inside its container
                              │
              ┌───────────────┼──────────────────────┐
              ▼               ▼                      ▼
      repo /data/       repo /models/<slug>/   Catalyst Model Serving
      (uploaded CSVs)   (portable scoring kit) (versioned REST endpoint)
```

**Try the live demo:** project
[`ml-lab/diabetes-automl`](https://foundry.atom.splittingatom.io/projects/ml-lab/diabetes-automl)
— a model trained from the Feature Store view `pima_diabetes_features`,
deployed at `serve.foundry.atom.splittingatom.io/ml-lab/diabetes-automl/diabetes-risk`,
with a Streamlit **Diabetes Risk Explorer** app consuming it at
`diabetes-risk.app.foundry.atom.splittingatom.io`.

## Launch the studio

1. Open your **Project page** and click **AutoML** in the left rail (under
   *Build*).
2. Click **Launch AutoML Studio**. This provisions a normal Application
   Workload (container `automl-studio`, 2 vCPU / 4 GiB / 10 GiB volume,
   subdomain `<project>-automl`, access tier *workspace* — any member of the
   Workspace can open it). First launch takes about a minute while the image
   pulls; after that the page shows **Open Studio**.
3. The studio appears in the project's **Workloads** grid like any other
   Application — same lifecycle, metrics, and logs.

Datasets and trained models live on the workload's persistent volume, so they
survive pod restarts. Deleting the workload deletes that local state — but
anything you **saved to the project** stays in git.

## Get data in

**Drag in a spreadsheet.** Drop a CSV or Excel file on the studio's home
page. The file is profiled (column types, warnings about IDs / missing
values / dates) and a copy is committed to the project repo under
**`/data`** for provenance — you'll see the commit in the project's history
as `AutoML Studio`.

**Or pick from the Feature Store.** The studio lists every **feature view**
and every **ready training dataset** your account can see in the Catalyst
Feature Store. One click imports the data (up to 200k rows) through the
lake's SQL endpoint using *your* credentials — Shield data policies and GBAC
apply exactly as they would in a notebook. Entity key columns come along but
are auto-classified as ID-like, so they're excluded from models
automatically.

## Train a model

Pick the column to predict (the studio ranks the promising ones), optionally
exclude columns, choose **Standard** or **Thorough** effort, and press
train. Training runs **inside the studio's own container** — nothing is
farmed out to shared services, and heavy training can't affect the platform.

The results page gives you honest, held-out evaluation: accuracy / R² with
baseline context, a decision cut-off slider, a calibration check ("can you
trust the percentages?"), per-column importance, live what-if sliders,
sensitivity curves, column insights, and the raw validation rows. See the
studio's built-in **Help** for the full feature guide.

## Save it to the project

**Save to project repo** on the results page commits a self-contained
scoring kit to **`/models/<slug>/`**:

| File | What it is |
|---|---|
| `model.json` | The trained XGBoost model (portable JSON, no pickle) |
| `feature_spec.json` | The preprocessing contract (columns, categories, date parts) |
| `signature.json` | Model Serving signature (input names/types) |
| `metrics.json` | Task, target, held-out metrics, row counts |
| `predict.py` | Standalone scorer — `pip install pandas xgboost`, then `python predict.py rows.csv` |
| `README.md` | Plain-English summary of what the model predicts and how well |

Saved models show up as tiles on the project's **AutoML page** with their
headline metric, and anyone can score data with `predict.py` — no Foundry
required.

## Deploy it as an endpoint

**Deploy as endpoint** publishes the model to
[Catalyst Model Serving](model-serving.md): the studio registers the booster
plus its signature (validated in the real serving image), creates the
deployment, waits for the pod to go healthy, and mints an API key — shown in
the studio and kept alongside the model.

```bash
curl -s -X POST "https://serve.foundry.atom.splittingatom.io/{ws}/{project}/{model}/infer" \
  -H "X-API-Key: csk_..." -H "Content-Type: application/json" \
  -d '[{"glucose": 148, "bmi": 33.6, "age": 50, ...}]'
# → {"predictions": [0.83], "model_version": "v1", ...}
```

Notes specific to AutoML deployments:

- **Numeric inputs only.** The endpoint feeds raw columns straight to the
  booster with no preprocessing, so only models whose inputs are all numbers
  can be deployed (the studio tells you when they aren't — you still get the
  scoring kit for those).
- **Binary classifiers return probabilities on plain `/infer`.** The model
  serves as a bare booster, so `?proba=true` is not supported — and not
  needed: for a yes/no model, `predictions` *is* P(positive class).
- Each deploy of the same slug registers a **new version**; promote /
  rollback / test console / metrics all live on the model's page under the
  project's **Models** tab, like any other served model.

## Build an application on it

Every Foundry workload is injected with `CATALYST_SERVING_URL` and
`CATALYST_SERVING_TOKEN` (workspace-scoped), so an app in the same Workspace
can call the endpoint **with zero secrets in the repo**:

```python
import os, requests
risk = requests.post(
    f"{os.environ['CATALYST_SERVING_URL']}/ml-lab/diabetes-automl/diabetes-risk/infer",
    headers={"X-API-Key": os.environ["CATALYST_SERVING_TOKEN"]},
    json=[{"pregnancies": 2, "glucose": 117, "blood_pressure": 72,
           "skin_thickness": 23, "insulin": 94, "bmi": 32.0,
           "diabetes_pedigree_function": 0.37, "age": 29}],
).json()["predictions"][0]
```

The demo's `apps/diabetes-risk/app.py` (in the `ml-lab/diabetes-automl`
repo) is a complete worked example: a Streamlit app deployed as a
run-from-repo Application workload, with live what-if sliders and
sensitivity curves driven by batch inference.

> ⚠️ **Don't add a `foundry.yaml` to a project that runs AutoML Studio.** A
> repo-root `foundry.yaml` overrides the process config of *every*
> Application workload in the project — including the studio, which would
> stop starting. Provision run-from-repo apps from the New Workload dialog
> instead.

## Requirements & administration

- **Container**: builtin `automl-studio` (application type, port 8000; image
  `workspace-automl-studio` in the Forgejo registry). Seeded by
  `docker/supabase/migrations/automl_studio_container.sql`; image built by
  `scripts/build-automl-studio.sh` on compute5 (the build host). The studio's XGBoost is
  pinned to the same minor as the `catalyst-mlserver` image so deployed
  boosters always load.
- **GBAC**: the studio acts with the workload's user-bound API key, which
  does **not** inherit super-admin. The user needs `features: reader` (to
  list/import from the Feature Store) and `workspaces: contributor` (so the
  deploy can provision the model pod). The group **`automl-runtime-access`**
  grants both — add studio users to it.
- **Quotas**: a deployed model counts against the per-user workspace cap
  (`COMPUTE_MAX_WORKSPACES_PER_USER`) and the per-workspace
  `max_model_deployments` limit.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Feature Store section missing, or "feature store request failed" | The user's key lacks `features: reader` — add them to `automl-runtime-access` |
| Deploy fails with "Workspaces edit access required" | Key lacks `workspaces: contributor` — same group |
| Deploy fails with "Workspace quota reached" | The model pod would exceed the per-user workspace cap — delete a stale workload or raise `COMPUTE_MAX_WORKSPACES_PER_USER` on the compute deployment |
| Deploy fails with "a deploying operation is already in flight" | A previous attempt left the deployment row stuck in `deploying` — delete the deployment from the model's page (or `DELETE …/deployment`) and redeploy |
| "Save to project" push fails after a long-lived studio | The managed git credential from provision time expired (~30 days) — restart the workload to re-clone with a fresh one |
| "This model uses category or date columns…" on deploy | Expected: serving is numeric-only for AutoML models. Use the scoring kit (`predict.py`) or re-train excluding those columns |
| Studio page blank right after launch | First boot: image pull + seed takes ~1 min; the AutoML page flips to **Open Studio** when the workload is ready |
