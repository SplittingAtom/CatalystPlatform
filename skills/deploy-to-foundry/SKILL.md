---
name: deploy-to-foundry
description: "Deploy a trained model and a Flask or Django web application to Foundry (Catalyst Foundry) so that a person gets a working URL: put source and the model file in a Foundry project with git, deploy the model privately and test it, deploy an application that calls the model and can read lake tables, wait until it is healthy, hand over the URL, and share it only when asked. Use when the user asks to deploy, host, publish, serve, ship or launch a model, a prediction service, a web app or a dashboard on Foundry or 'on the platform', to save an XGBoost model for serving, to update, roll back, share or delete something deployed there, or to find out why a Foundry deployment failed. Includes Flask and Django templates and a training script pinned to the serving image."
---

# Deploy to Foundry

Foundry keeps a project's source in a git repository, runs models behind an
endpoint and runs web applications behind a URL with sign-in. You do the
thinking, coding and training where you are. Foundry stores, runs and shares.

Two channels, never mixed:

- **Files travel by git.** Source and the model file are committed and pushed
  to the project's repository. Never pass a file's content as a tool argument.
- **Commands travel by the Foundry MCP tools**: `deploy_model`, `test_model`,
  `deploy_app`, `get_deployment`, `rollback_deployment`, `share_deployment`,
  `release_update`, `delete_deployment`. Your client may show them with a
  prefix in front of these names.

Five rules hold for everything below:

1. **Start, then poll.** A deploy tool returns at once with `operation.id` and
   a `next` sentence. Then call `get_deployment` about every 10 seconds (wait
   with `sleep 10` in the shell between calls) until `operation.done` is true.
   No tool waits for you, and a call that takes long is cut off by the client.
   Follow `next`: it names the exact call.
2. **Private first.** `deploy_model` and `deploy_app` create things only their
   owner can use, and they do not ask. Sharing is a separate step.
3. **Ask before the three approval tools.** `share_deployment`,
   `release_update` and `delete_deployment` affect other people or cannot be
   undone. Call them only when the person asked for that outcome, and expect
   your client to ask the person to approve the call as well.
4. **No keys in the repository.** Foundry gives a running application what it
   needs as environment variables. You never see, print or commit a credential.
5. **You cannot open the application.** Its URL is behind sign-in. Your
   evidence that it works is `get_deployment` (state and health), the logs and
   `test_model`. Say that; the person does the final check in a browser.

Details that do not fit here: [references/tools.md](references/tools.md) (every
argument and result field) and
[references/troubleshooting.md](references/troubleshooting.md) (what each
failure means and what to do).

## What must be in place

Check these before you build anything, and tell the person plainly if one is
missing. Each is fixed by a person, not by you.

| Need | How to check | If it is missing |
|---|---|---|
| The Foundry tools | `list_workspaces` answers and lists a workspace | The Foundry connector is off, or the person has no Foundry workspace. An empty list with a reason means the key is a service account's: a personal sign-in is needed. |
| Push access to the workspace's git organization | `git ls-remote <clone_url>` succeeds once the project exists | In Kaiju a Workspace admin connects the Foundry git organization (Settings, Git organizations). In Claude Code the person's own git credentials for Foundry's git host are used. See "If you cannot push" below. |
| A package index | The `pip install` of Step 2 succeeds | XGBoost, MLflow, Flask and Django are not in a Kaiju sandbox. If pip is refused or cannot connect, a Workspace admin must allow `pypi.org` and `files.pythonhosted.org`. |

`workspace_ref` is the workspace's slug from `list_workspaces`. It is also the
name of its git organization.

## The project

One project holds everything: source, training script, model file. One project
runs **one application**, because `foundry.yaml` applies to every application
created from it.

```text
foundry.yaml              how Foundry starts the application; which lake tables it may read
requirements.txt          the application's dependencies only (Flask or Django, gunicorn)
app.py                    Flask; for Django: manage.py and webapp/
config.py                 which model the application calls, its title, an optional lake query
features.py               the model's input columns; imported by the application and by training
foundry_client.py         calls the model and the lake with the injected credentials
train/train.py            trains, compares with a baseline, saves the model with its signature
train/requirements.txt    training libraries, pinned to Foundry's serving image
models/<model>/model.tar.gz   the model file Foundry deploys
models/<model>/metrics.json   error of the model and of the baseline, date ranges
models/<model>/sample.json    records for test_model
```

Names: a model name is lower case letters, digits and `-`, starts with a
letter, at most 63 characters. An application name is the same alphabet, at
most 31. A project name is letters, digits, `.`, `_`, `-`, at most 100.

## Step 1: the project and a working copy

1. `list_projects` for the workspace. Reuse the project if the person named
   one. Otherwise `create_project` (`workspace_ref`, `name`, optional
   `description`); it is private and its result carries `clone_url`.
2. Clone it with git and work in the clone. In Kaiju use the plain `https://`
   URL, spelled exactly as given, with no user name or token in it; work under
   `/workspace`.
3. Copy a template from this skill's folder (the folder this file is in) into
   the clone's root, and the training folder beside it:

   ```bash
   cp -r <skill>/templates/flask/. .      # or templates/django/.
   cp -r <skill>/templates/train train
   printf '.venv/\n__pycache__/\n*.pyc\nmlruns/\n' > .gitignore
   ```

Do not pass these files through `write_project_files`. That tool is for a
small text edit from a client that cannot push.

## Step 2: train and save the model

Train in a virtual environment with the serving image's versions. A model
saved with other versions can fail to load in Foundry.

| Library | Version in Foundry's serving image |
|---|---|
| xgboost | 3.2.0 |
| scikit-learn | 1.5.2 |
| lightgbm | 4.5.0 |
| pandas | 2.2.3 |
| mlflow | 2.17.2 |

```bash
python -m venv /workspace/.venv-train            # any folder outside the clone
/workspace/.venv-train/bin/pip install -r train/requirements.txt
/workspace/.venv-train/bin/python train/train.py --csv train/daily.csv --name <model>
/workspace/.venv-train/bin/python <skill>/scripts/check_model.py models/<model>/model.tar.gz
```

- **Data.** Aggregate in SQL in the lake first (for example one row per day)
  and bring only the result to where you train. `train.py` reads a CSV with
  the date and the value to predict. `--demo` uses made-up data, to try the
  steps; never deploy a demo model as the answer to a real task.
- **Features.** Edit `features.py` to the columns your model needs. The
  application imports the same file, so the two cannot drift apart. Keep every
  column a float: the signature then says `double`, which accepts any number.
- **Honest evaluation.** `train.py` holds out the last days, which the model
  never saw, and prints the model's error beside a baseline (the value seven
  days earlier). Report both numbers. If the model does not beat the baseline,
  say so.
- **The signature is mandatory.** Foundry refuses a model without one. The
  script saves an MLflow model directory with `infer_signature` and tars its
  contents, so `MLmodel` sits at the archive's root:

  ```python
  from mlflow.models import infer_signature
  signature = infer_signature(X, model.predict(X))        # X is a pandas DataFrame with named columns
  mlflow.xgboost.save_model(model, "out/model", signature=signature, model_format="ubj")
  # then: tar czf models/<model>/model.tar.gz -C out/model .
  ```

  Supported flavors are xgboost, sklearn, lightgbm and pyfunc. A pyfunc model
  deploys only if every line of its `requirements.txt` is already satisfied by
  the serving image; nothing is installed when a model starts.
- A model file may be up to 1 GiB. Git LFS is not supported from a Kaiju
  sandbox, so the file is committed as an ordinary file.

## Step 3: push, deploy the model, test it

```bash
git add -A && git commit -m "Add the model and its training script" && git push origin HEAD:main
```

1. `deploy_model` with `workspace_ref`, `project_ref` (the repository name),
   `name` (the model's name). The file is read from
   `models/<name>/model.tar.gz` on the default branch; pass `path` or `ref`
   only when yours differ.
2. Poll `get_deployment` with `kind=model` and the `operation_id` you were
   given. Steps are `validating`, then `starting`; together they usually take
   1 to 3 minutes. Stop when `operation.done` is true.
3. If `operation.status` is `failed`, `operation.reason` says what to fix (no
   signature, an unsupported flavor, the loader's own error). Fix, push, call
   `deploy_model` again. A failed version never replaces one that is serving.
4. `test_model` with `records` set to the content of
   `models/<name>/sample.json`: 1 to 100 objects whose keys are exactly the
   signature's column names. A wrong column or type is refused with the
   expected columns named. Compare the predictions with what the model gave
   where you trained it.

The model is now private: it answers you through `test_model`, and it answers
applications **you** own. Nobody else can call it.

## Step 4: the application

1. In `config.py` set `MODEL = "<workspace_ref>/<project_ref>/<model name>"`
   (`endpoint_path` from `get_deployment`, without its leading slash) and the
   title.
2. Leave `foundry_client.py` as it is. It calls the model at
   `$CATALYST_SERVING_URL/<MODEL>/infer` with the header
   `X-API-Key: $CATALYST_SERVING_TOKEN`; Foundry sets both in every
   application. The request body is a JSON array of records; the answer is
   `{"predictions": [...], "model_version": "v1", "request_id": "..."}`.
3. **Lake access is opt-in.** An application gets no lake key unless
   `foundry.yaml` lists the tables it reads:

   ```yaml
   app:
     lake_tables:
       - nyc.tlc_gold.daily_trips        # catalog.namespace.table, at most 50, no wildcards
   ```

   Then `CATALYST_API_URL` and `CATALYST_API_KEY` are set, and the key can do
   one thing: `POST /query/sql` with a single `SELECT` over those tables, with
   the owner's permissions, row filters and masks applied. Put the query in
   `config.LAKE_SQL`; `foundry_client.lake_rows` runs it. An application that
   only calls a model needs no lake access: leave the list empty. The
   `catalyst_lake` module of Foundry's notebooks is not importable in an
   application.
4. `foundry.yaml` tells Foundry how to start the application. Keep the
   template's shape:

   ```yaml
   app:
     command: foundry-app-run -- gunicorn --bind 0.0.0.0:8080 --workers 2 app:app
     port: 8080
     health_path: /healthz
     lake_tables: []
   ```

   `foundry-app-run` installs the root `requirements.txt` into a virtual
   environment on the application's volume and then runs the command from the
   repository root. The command must bind `0.0.0.0` on `port`. `health_path`
   must answer 200 without signing in and without calling the model or the
   lake; Foundry restarts an application whose health path stops answering.
5. Keep `requirements.txt` small and pinned. The application does not need
   xgboost, pandas or mlflow: the model runs in Foundry, not in the
   application. A first start has five minutes for install and start together.
6. **Start it where you are before you push.** A first start that fails in
   Foundry is slow to recover from (see the limits below).

   ```bash
   python -m venv /workspace/.venv-app
   /workspace/.venv-app/bin/pip install -r requirements.txt
   /workspace/.venv-app/bin/python <skill>/scripts/check_app.py . --page '/?day=2027-01-15'
   ```

   It checks `foundry.yaml`, starts the command, waits for the health path,
   requests the page and stops. The model and the lake are replaced by a local
   stand-in, so it passes without Foundry and proves only that the application
   starts and answers.
7. Commit and push to `main`.

The templates use a `GET` form and keep no sessions, so they need no database
and no secret. If you add posted forms or sessions to the Django template, read
the comment in `webapp/settings.py` first.

## Step 5: deploy the application

1. `deploy_app` with `workspace_ref`, `project_ref`, `name` (the application's
   name). Nothing else is needed: the container defaults to `python-app`, the
   URL's first label to `<workspace>-<project>-<name>`, and command, port and
   health path come from `foundry.yaml`. A new application runs the project's
   default branch; `ref` is used only for a later deploy to an existing one.
2. Poll `get_deployment` with `kind=app`. A first start has one step, `start`,
   and can take a few minutes while dependencies install. Stop when
   `operation.done` is true.
3. When `state` is `running`, `url` is where it serves and `access` is
   `private`. Read the last lines with `get_runtime_logs` (`workspace_ref`,
   `runtime_id` from `get_deployment`, `tail` up to 500) and check that they
   show the server listening and no errors.
4. If it failed, `operation.reason` and `operation.log_tail` say why. See the
   limits below before you try again.

## Step 6: hand it over

Tell the person, in plain words:

- the URL, and that it is private: only they can open it, after signing in;
- what you verified (model test predictions, state `running`, health, log
  lines) and that you could not open the page yourself;
- the model's error beside the baseline's, with the date ranges;
- the project, the commit, the model version (`serving`, such as `v1`) and the
  names to use with the tools;
- that nothing is shared yet, and what sharing would mean.

Then stop. Do not share on your own initiative.

## Sharing, when the person asks

`share_deployment` with `workspace_ref`, `project_ref`, `kind`, `name` and
`access`:

| `access` | Application | Model |
|---|---|---|
| `private` | only the owner | only the owner, through `test_model` and the owner's applications |
| `workspace` | every member of the workspace, after signing in; the App Launcher lists it for them | every application and notebook in the workspace, and holders of its keys |
| `authenticated` | anyone with a Catalyst login | not offered |
| `public` | anyone on the internet; workspace admins only, where the platform allows it | not offered by this tool |

- Say what the chosen level exposes before you call it, and report the
  previous and new access from the answer. It takes effect within seconds.
- **Sharing the application does not require sharing the model.** The
  application calls the model with its own token, so a private model behind a
  shared application answers for everyone who can open the application. Share
  the model only if the person wants other applications or notebooks in the
  workspace to call it.
- Only the owner can change access. `access=private` closes it again.

## Later changes

| Target is | New model version or new application commit | Return to an earlier version |
|---|---|---|
| private | push, then `deploy_model` or `deploy_app` (with `ref` if not `main`) | `rollback_deployment` |
| shared | push, then `release_update` (ask first) | `release_update` with `action=rollback` (ask first) |

The private tools refuse a shared target and name `release_update`;
`release_update` refuses a private one. Do not work around either refusal.
A new model version replaces the old one without downtime. An application
deploy runs `fetch`, `install`, `checkout`, `restart`, `start`.

`delete_deployment` removes an application (its volume and URL) or a model
(its endpoint and every registered version). Without `confirm=true` it changes
nothing and says exactly what would be removed and who uses it: show the
person that answer, and call it with `confirm=true` only after they agree. The
repository is never touched.

## Limits you must not paper over

Say these to the person when they apply. Each is how the platform behaves
today.

- **A failed start is not rolled back.** If a deploy to a running application
  fails at step `start`, the previous version is no longer running and Foundry
  does not restore it. Roll back yourself (`rollback_deployment`, or
  `release_update` with `action=rollback` for a shared application) or push a
  fix and deploy again. A failure at `fetch`, `install` or `checkout` leaves
  the previous version serving.
- **A first start that fails cannot be fixed by pushing alone.** The
  application keeps the commit it was created from, and a deploy needs a
  running application. Push the fix, call `deploy_app` once and follow it; if
  it is refused or fails because the application is not running, the way out
  is to ask the person to approve `delete_deployment` for the failed
  application and then call `deploy_app` again. Starting it again with
  `start_runtime` runs the same failing commit. This is why Step 4 starts the
  application locally first.
- **Command, port and health path are fixed when the application is created.**
  A later edit of them in `foundry.yaml` is not applied by `deploy_app`. Change
  them with `update_runtime` (`runtime_id` from `get_deployment`), or delete
  and create again. A changed `lake_tables` list applies when the application
  is next stopped and started (`stop_runtime`, `start_runtime`), not on deploy.
- **Only the owner can update, roll back, share or delete an application**
  (or a platform super-admin). A workspace admin who does not own it cannot.
- **A private model answers only its owner's applications.** If someone else
  deploys the application, its calls to your private model get 403.
- **An application shows its lake data to everyone who can open it**, with the
  owner's rights. List only tables that every viewer may see.
- **Issues are switched off on Foundry's git server.** Do not try to file one
  there; pull requests and their comments work. Report problems to the person.
- **The pusher shown in git may be a shared bot**, not the person, when you
  push from Kaiju. The Foundry tools act as the person; say who deployed.
- **Limits on calls**: 2 changing calls at a time and 10 a minute per person.
  `get_deployment` is not counted. On a "limit was reached" refusal, wait a
  minute.
- **One replica.** An application has a single instance and restarts on each
  deploy; expect a short interruption.

## If you cannot push

Say so; do not switch silently. The fallback loses the "no file through the
model" property and must be reported as a workaround:

- Source: `write_project_files` (1 to 100 files, 4 MiB in total, text or
  base64). It overwrites and deletes without asking, so send only the files
  you mean to change.
- The model file: the person uploads it in the Foundry portal (the project's
  page, Workloads, Models, Deploy Model, Upload a file). Do not send a model
  through `write_project_files`.

## Report

End with a short report, not raw tool output:

1. What exists: workspace, project, commit, model name and version,
   application name, each one's state and access.
2. Where: the application's URL. For the model, `endpoint_path`.
3. Evidence: the `test_model` records and predictions, the health and the log
   lines you read, the model's error and the baseline's with date ranges.
4. What the person approved (sharing, an update of something shared, a
   deletion) and what they still have to do: open the URL, decide on sharing.
5. Anything that broke or needed a workaround, in one line each.
