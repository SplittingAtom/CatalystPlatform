# Kaggle → Feature Store demo pipeline

Tooling that built the 30-dataset Feature Store demo corpus (2026-08-01):
30 public Kaggle datasets ingested to `kaggle.datasets.*` (gold tier), each
registered as a feature view, plus the Foundry workspace `featureset-demos`
with one project + example notebook per feature set.

## Files

| file | purpose |
|---|---|
| `pipeline.py` | One dataset end-to-end: anonymous Kaggle download → polars cleanup (snake_case columns, event-time synthesis, 100k row cap) → parquet upload via `/ingest/bulk` → entity + feature-view registration via `/features/*` |
| `specs.json` | Declarative spec per dataset (slug, table, entity, keys, event-time source, feature columns) |
| `spec_iris.json` | The iris smoke-test spec (run first when validating changes) |
| `run_all.py` | Runs every spec, idempotent via `ledger.json` (re-run resumes failures only) |
| `gen_projects.py` | Creates the Foundry projects and commits `README.md` + `example.ipynb` to each via the BFF |

## Usage

```bash
export CATALYST_EMAIL=...      # account with ingest + feature-store rights
export CATALYST_PASSWORD=...
.venv/bin/python scripts/kaggle-featureset-demos/run_all.py       # ingest + register
.venv/bin/python scripts/kaggle-featureset-demos/gen_projects.py  # Foundry projects
```

## Gotchas learned building this

- Public Kaggle datasets download anonymously from
  `https://www.kaggle.com/api/v1/datasets/download/{owner}/{slug}` — no API key.
  Some slugs return 403; probe with a ranged curl and pick an alternate.
- `/ingest/bulk?domain=X&database=Y&quality=gold` creates the namespace and
  table from an uploaded parquet in one call (table name = file basename).
- Feature views require a timestamp/date `event_time_column`; the pipeline
  synthesizes `as_of` (or `season_ts` from year columns) when the dataset has none.
- `/auth/login` is rate-limited — the token is cached; never log in per-item.
- Foundry workspace visibility is membership-based: orgs created by the API
  service account need target users added to a team before they see the workspace.
