#!/usr/bin/env python
"""Create one Foundry project per feature set, each with README + example notebook."""
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from pipeline import API, get_token

SCRATCH = Path(__file__).parent
BFF = "https://foundry.atom.splittingatom.io/bff"
ORG = "featureset-demos"
LEDGER = SCRATCH / "projects_ledger.json"


def log(msg: str) -> None:
    print(f"[gen] {msg}", flush=True)


def pretty(name: str) -> str:
    return name.replace("_", " ").title()


def view_detail(view: str, token: str) -> dict:
    r = requests.get(f"{API}/features/views/{view}", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    r.raise_for_status()
    return r.json()


def make_readme(spec: dict, view: dict) -> str:
    table = f"kaggle.datasets.{spec['table']}"
    feats = "\n".join(f"| `{c['name']}` | {c.get('description') or ''} |" for c in view["feature_columns"])
    keys = ", ".join(f"`{k}`" for k in view["key_columns"])
    return f"""# {pretty(spec['table'])} — Feature Set Demo

{spec.get('desc', '')}

**Source:** [Kaggle — {spec['slug']}](https://www.kaggle.com/datasets/{spec['slug']})

## Where the data lives in Catalyst

| | |
|---|---|
| Iceberg table | `{table}` |
| Feature view | `{view['name']}` |
| Entity | `{view['entity']}` (key: {keys}) |
| Event-time column | `{view['event_time_column']}` |

## Features

| column | description |
|---|---|
{feats}

## Run the example notebook

1. From this project's page in Foundry, launch a **JupyterLab** runtime.
2. Open `example.ipynb`.
3. Authentication: the notebook reads `CATALYST_TOKEN` (a JWT) or
   `CATALYST_EMAIL` / `CATALYST_PASSWORD` from the environment, and falls
   back to an interactive prompt. Never hardcode credentials in the notebook.

The notebook shows how to: read the feature-view registration, pull the
features with SQL, profile them, and build a leakage-safe point-in-time
training frame with the Feature Store's training-dataset preview API.
"""


def code(src: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": src.splitlines(keepends=True)}


def md(src: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": src.splitlines(keepends=True)}


def make_notebook(spec: dict, view: dict) -> str:
    table = f"kaggle.datasets.{spec['table']}"
    view_name = view["name"]
    event = view["event_time_column"]
    keys = view["key_columns"]
    feat_names = [c["name"] for c in view["feature_columns"]]
    sel_cols = list(dict.fromkeys(keys + [event] + feat_names))
    col_list = ", ".join(f'"{c}"' for c in sel_cols)

    cells = [
        md(f"""# {pretty(spec['table'])} — using this feature set from the Catalyst Feature Store

{spec.get('desc', '')}

*Source dataset: [Kaggle — {spec['slug']}](https://www.kaggle.com/datasets/{spec['slug']})*

This notebook demonstrates the full loop against the **`{view_name}`** feature view:

1. Authenticate to the Catalyst API
2. Inspect the feature-view registration (entity, keys, event time, features)
3. Pull the feature data with SQL into a DataFrame
4. Profile the features
5. Build a leakage-safe point-in-time training frame via the training-dataset preview API"""),
        code(f"""import os
import getpass

import requests

API = os.environ.get("CATALYST_API_URL", "https://catalyst-api.atom.splittingatom.io")


def get_token() -> str:
    \"\"\"Resolve a Catalyst JWT: env token first, then env/interactive login.\"\"\"
    token = os.environ.get("CATALYST_TOKEN")
    if token:
        return token
    email = os.environ.get("CATALYST_EMAIL") or input("Catalyst email: ")
    password = os.environ.get("CATALYST_PASSWORD") or getpass.getpass("Catalyst password: ")
    resp = requests.post(f"{{API}}/auth/login", json={{"email": email, "password": password}}, timeout=30)
    resp.raise_for_status()
    return resp.json()["access_token"]


HDRS = {{"Authorization": f"Bearer {{get_token()}}"}}
print("Authenticated against", API)"""),
        md("## 2. Inspect the feature-view registration"),
        code(f"""VIEW = "{view_name}"
TABLE = "{table}"

view = requests.get(f"{{API}}/features/views/{{VIEW}}", headers=HDRS, timeout=30).json()

print("entity:          ", view["entity"])
print("key columns:     ", view["key_columns"])
print("event-time column:", view["event_time_column"])
print("features:")
for col in view["feature_columns"]:
    print("  -", col["name"])"""),
        md("## 3. Pull the features with SQL\n\nCatalyst executes SQL against the Iceberg table and returns a columnar JSON payload."),
        code(f"""import pandas as pd

sql = 'SELECT {col_list} FROM {table} LIMIT 5000'
resp = requests.post(f"{{API}}/query/sql", json={{"sql": sql}}, headers=HDRS, timeout=120)
resp.raise_for_status()
payload = resp.json()

df = pd.DataFrame(payload["data"])
df["{event}"] = pd.to_datetime(df["{event}"])
print(f"{{len(df)}} rows x {{len(df.columns)}} columns")
df.head()"""),
        md("## 4. Profile the features"),
        code("""summary = df.describe(include="all").T
summary["null_count"] = df.isna().sum()
summary"""),
        code(f"""import matplotlib.pyplot as plt

numeric_cols = df.select_dtypes("number").columns.tolist()
fig, axes = plt.subplots(1, 2, figsize=(13, 4))

if numeric_cols:
    df[numeric_cols[0]].dropna().astype(float).hist(bins=30, ax=axes[0])
    axes[0].set_title(f"Distribution of {{numeric_cols[0]}}")

df.set_index("{event}").sort_index().resample("MS").size().plot(ax=axes[1])
axes[1].set_title("Rows per month (event time)")
plt.tight_layout()
plt.show()"""),
        md(f"""## 5. Point-in-time training frame

The Feature Store can join features onto a *spine* (a set of entity keys + timestamps)
**as of each spine row's timestamp** — no future leakage. Here we use the feature table
itself as the spine and preview the generated join."""),
        code(f"""preview_body = {{
    "spine": {{
        "type": "table",
        "identifier": TABLE,
        "timestamp_column": "{event}",
    }},
    "feature_views": [{{"view": VIEW}}],
    "limit": 10,
}}
resp = requests.post(
    f"{{API}}/features/training-datasets/preview",
    json=preview_body, headers=HDRS, timeout=120,
)
resp.raise_for_status()
preview = resp.json()

print("point-in-time SQL generated by the Feature Store:")
print(preview["generated_sql"][:1200])
pd.DataFrame(preview["data"])"""),
        md(f"""## Where to go next

- Feature Store UI: [catalyst.atom.splittingatom.io/features](https://catalyst.atom.splittingatom.io/features)
- Register a training dataset (`POST /features/training-datasets`) to materialize the
  point-in-time join as an Iceberg table you can version and pin.
- Query `{table}` alongside any other lake table — it is a normal Iceberg table."""),
    ]
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "cells": cells,
    }
    return json.dumps(nb, indent=1)


def bff_put_file(repo: str, path: str, content: str, message: str, token: str) -> dict:
    r = requests.put(
        f"{BFF}/projects/{ORG}/{repo}/file",
        json={"path": path, "content": content, "message": message, "branch": "main"},
        headers={"Authorization": f"Bearer {token}"}, timeout=60,
    )
    r.raise_for_status()
    return r.json()


def ensure_project(repo: str, description: str, token: str) -> None:
    r = requests.post(
        f"{BFF}/workspaces/{ORG}/projects",
        json={"name": repo, "private": False, "description": description[:200]},
        headers={"Authorization": f"Bearer {token}"}, timeout=60,
    )
    if r.status_code == 201:
        log(f"project {repo} created")
    elif r.status_code == 409:
        log(f"project {repo} already exists")
    else:
        raise RuntimeError(f"project create failed {r.status_code}: {r.text[:300]}")


def run_one(spec: dict, token: str) -> None:
    view_name = spec.get("view") or f"{spec['table']}_features"
    view = view_detail(view_name, token)
    repo = spec["table"].replace("_", "-")
    ensure_project(repo, spec.get("desc", ""), token)
    bff_put_file(repo, "README.md", make_readme(spec, view),
                 f"Document {view_name} feature set", token)
    bff_put_file(repo, "example.ipynb", make_notebook(spec, view),
                 f"Add example notebook for {view_name}", token)
    log(f"DONE {repo}")


def main() -> None:
    specs = json.loads((SCRATCH / "specs.json").read_text())
    specs.append(json.loads((SCRATCH / "spec_iris.json").read_text()))
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    token = get_token()
    for spec in specs:
        t = spec["table"]
        if ledger.get(t) == "ok":
            log(f"skip {t}")
            continue
        try:
            run_one(spec, token)
            ledger[t] = "ok"
        except Exception as e:
            log(f"FAIL {t}: {e}")
            ledger[t] = f"fail: {e}"
        LEDGER.write_text(json.dumps(ledger, indent=2))
        time.sleep(1)
    ok = sum(1 for v in ledger.values() if v == "ok")
    log(f"projects done: {ok}/{len(specs)}")


if __name__ == "__main__":
    main()
