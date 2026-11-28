# Feature Store (Features)

An offline feature store built as a **thin registry over Iceberg tables you
already own** — no new storage, no data copies. Spec: "Feature Store — Offline
Registry over Iceberg Tables" (Hadron 3f95f4fa, v0.2). All three phases are
live: P1 registry, P2 training datasets (point-in-time ASOF joins with
snapshot pinning), P3 discovery + MCP agent surface.

Feature views and ready training datasets are also importable with one click
into a Foundry project's [AutoML studio](workspaces/automl.md) for no-code
model building.

## Concepts

- **Entity** — a named join key with a description. Composite (multi-column,
  ordered) keys are first-class, e.g. `trip_location = [vendor_id,
  pulocation_id]`.
- **Feature View** — an annotation on an existing Iceberg table designating
  columns as features for one entity, with an event-time column and an
  optional TTL (max staleness at join time).
- **Training Dataset** — a materialized, reproducible point-in-time join
  executed by DuckDB `ASOF JOIN` with every source table pinned to an Iceberg
  snapshot. Regenerate re-runs the stored SQL against the stored pins —
  identical content regardless of subsequent writes (row count + row multiset;
  physical row order is not part of the contract).

## API

Registry endpoints live under `/features` (also mounted at
`/api/v1/features`), GBAC module `features`:

```
POST   /features/entities              GET  /features/entities
GET    /features/entities/{name}?include_candidates=true
POST   /features/entities/{name}/context      # latest in-TTL values per key
DELETE /features/entities/{name}
POST   /features/views                 GET  /features/views?entity=&table=
GET    /features/views/{name}?include_freshness=true
PATCH  /features/views/{name}          DELETE /features/views/{name}
GET    /features/badges                # table → (view, entity) map for listings
GET    /features/search?q=             # substring search over views
```

Training datasets (P2):

```
POST   /features/training-datasets            # 202 — async build via scheduler
POST   /features/training-datasets/preview    # same generated SQL, ≤500 rows
GET    /features/training-datasets[?status=&output_table=]
GET    /features/training-datasets/{id}       # detail incl. pin health
POST   /features/training-datasets/{id}/regenerate
POST   /features/training-datasets/{id}/cancel
GET    /features/training-datasets/{id}/download?limit=&offset=
```

Validation philosophy (spec D2/D3): **hard errors only for correctness
breakers** — table missing, key/event-time/feature columns missing,
non-timestamp event time, NULL spine timestamps, missing spine entity keys.
Everything else is a structured warning in the response
(`static_event_time`, `ttl_on_static_table`, `feature_overlaps_key`,
`future_spine_rows` with counts, `feature_name_collision`), never a block.

## Building a training dataset (walkthrough)

A training dataset answers: *for each labeled example, what did the features
look like at that moment?* Three ingredients:

1. **The spine** — your label rows: entity key(s), an observation timestamp,
   and any label columns. It defines *what* you're predicting and *as of when*.
2. **Feature views** — registered feature sets supplying the inputs.
3. **The point-in-time join** — for every spine row, each view contributes
   the latest feature values *at or before that row's timestamp*. Generated,
   never hand-written; this is what prevents label leakage. Sources are
   snapshot-pinned so the dataset is reproducible.

### Where to start

- **Query tool** — run a query that produces your spine (keys + timestamp +
  labels), then click **Training Dataset** in the results toolbar. The
  wizard opens with the query prefilled as a SQL spine and the timestamp
  column guessed from the result schema. Best when labels need logic.
- **Entity detail** (Features tab → entity → **New Training Dataset**) —
  the entity's views come preselected. Best when starting from "train on
  this entity."
- **Features tab → Training Datasets → New** — the blank wizard; the spine
  can be an existing table or SQL.

All three land in the same wizard: **Spine → Feature Views → Preview →
Output**.

### The wizard

- **Spine**: an existing table + its timestamp column, or a SQL query. Keep
  it to *keys + timestamp + labels* — don't select columns a feature view
  already provides (a spine/view name collision currently passes preview but
  fails the build's Iceberg write — CAT-182).
- **Feature Views**: check the views to join, optionally a per-view column
  subset (unchecked = all). Each view's entity key columns must exist in the
  spine.
- **Preview**: the same generated SQL as the real build, capped at 500 rows,
  plus validation warnings. NULL spine timestamps are rejected here.
- **Output**: dataset name (`^[a-z][a-z0-9_]*$`) and the output
  namespace.table — always an Iceberg table (convention: `ml.training.*`).
  409 = that table already exists.

### After Create

The POST returns **202** — builds are asynchronous (`feature_dataset_build`
scheduler job). Status walks `pending → building → ready` (or `failed` with
a message); the UI polls, and the detail view shows the generated SQL, build
report, row count, and pin health. `Regenerate` re-runs; `Cancel` interrupts
a running build.

### Consuming it

A ready dataset is a normal lake table plus a registry entry:

- SQL anywhere: `SELECT * FROM ml.training.<name>` (Query tool, notebooks
  via `catalyst_lake.df(...)`).
- API: `GET /features/training-datasets/{id}/download` (JSON columnar,
  ≤10k rows/page) or `GET /arrow` for up to 1M rows in one shot.
- **AutoML**: ready datasets appear automatically in a Foundry project's
  [AutoML studio](workspaces/automl.md) picker for no-code training.

Access: reading/previewing needs `features: reader`; creating needs
`features: contributor`; Shield table policies apply to every referenced
table. Worked example: `ml.training.pima_from_query_demo` — a two-column
spine (`SELECT row_id, as_of FROM kaggle.datasets.pima_diabetes`) joined
with `pima_diabetes_features`, 768 rows.

## Training-dataset builds

The build path (`core/feature_dataset_builder.py`) composes:

1. **PIT SQL generation** (`core/feature_pit_sql.py`) — one `ASOF LEFT JOIN`
   per feature view, TTL applied as a post-join validity mask (staler than
   TTL → NULL, rows never dropped), multiple views composing left-to-right,
   composite keys supported. Pure function: identical inputs → byte-identical
   SQL.
2. **Snapshot pinning** (`core/feature_snapshot_pins.py`) — every source
   table (feature tables and spine tables) resolved to its current snapshot
   before the build; scans execute against the pinned snapshots. Expired
   pins fail loudly (`PinExpiredError`), never return a wrong result.
3. **Deadline + cancel** (`core/feature_build_runner.py`, CAT-137) — the
   DuckDB call runs under a real deadline: `con.interrupt()` on timeout or
   cancel, worker thread verified freed. `POST .../cancel` sets
   status=`cancelling`; a watchdog thread polls the row and interrupts the
   query in whichever process runs the build. Default deadline
   `FEATURE_BUILD_TIMEOUT_SECONDS` (1800s); preview is capped at
   `FEATURE_PREVIEW_TIMEOUT_SECONDS` (120s) and 500 rows.
4. **Output landing** — always an Iceberg table (D5); the download endpoint
   reads the landed table. Builds run as `feature_dataset_build` scheduler
   jobs owned by the requesting user (`FEATURE_BUILD_INLINE=1` runs them in
   an API thread for local dev).
5. **Data policies** (H3) — every pinned table is registered with Shield
   denials, row filters and column masks already applied (the same
   registration-time enforcement as `/query/sql`, CAT-216), and the SQL
   spine must be a single statement.
   - **Preview** applies the *requesting user's* policies.
   - **Builds** run as the *dataset owner*: the creator, and a regenerate
     keeps the original owner (taken from the previous build job's
     `owner_id`, never from job config). The owner's policies are resolved
     at run time on the worker; an unknown, inactive or missing owner fails
     the build while `data_policies` is on.
   - The build output is a **new Iceberg table**. Anyone who reads it sees
     the owner-scoped (already filtered and masked) rows, governed by the
     policies on the *output* table, not by the source tables' policies for
     the reader. Put policies on the output table, or keep it in a
     restricted namespace, when readers must not see what the owner sees.

Size caps and limits: preview ≤500 rows; download ≤10,000 rows per request;
build memory is bounded by the DuckDB config (`DUCKDB_MEMORY_LIMIT`). Very
wide spines × long histories can spill — the deadline is the backstop.

## Pin protection (maintenance)

Snapshot expiry consults the registry before expiring
(`core/feature_pin_protection.py`, spec D1): pins held by datasets younger
than `FEATURE_PIN_PROTECTION_DAYS` (default 90) are protected — the expiry
cutoff clamps to the oldest protected snapshot. Registry unavailable →
expiry refuses (fail-closed). Older pins may expire; the dataset page then
shows dead pins and disables Regenerate honestly.

## Table-property projection

Every feature-view create/update/delete commits `catalyst.feature-view.*`
properties through the normal Iceberg commit path, so any standard client
(PyIceberg, Feast `IcebergSource`, Trino) sees the feature contract in
`loadTable`:

```
catalyst.feature-view              = "trip_stats"
catalyst.feature-view.entity       = "trip_location"
catalyst.feature-view.keys         = "vendor_id,pulocation_id"
catalyst.feature-view.event-time   = "tpep_pickup_datetime"
catalyst.feature-view.ttl-seconds  = "2592000"          # absent when no TTL
catalyst.feature-view.features     = "fare_amount,tip_amount,trip_distance"
```

Deleting a view removes exactly these keys and nothing else.

## Freshness

`GET /features/views/{name}?include_freshness=true` reports
`max(event_time)` computed from Iceberg manifest column bounds
(`core/feature_column_bounds.py`) — cost is proportional to manifest count,
never a table scan. The same mechanism detects static event times at
registration.

## Events

`feature.entity.created`, `feature.view.created|updated|deleted`,
`feature.dataset.build_started|ready|build_failed` on the `events:features`
stream (standard envelope, module `features`), persisted to
`catalyst.system.events` by the event-log drain. A Reaction can trigger on
`feature.dataset.ready`.

## MCP agent surface

Six tools on the platform MCP server (`/mcp`, proxying the REST API with the
caller's credentials — API-equivalent RBAC):

| Tool | Purpose |
|---|---|
| `list_entities` | Discovery — what does the lake know about? |
| `search_features(text)` | Find views by name/description/entity/column/tag |
| `get_feature_view(name)` | Contract read: entity, columns, TTL, freshness |
| `build_training_set(...)` | Agent-driven PIT dataset build (async, pinned) |
| `get_training_dataset(id)` | Poll build status, pins, generated SQL |
| `get_entity_features(entity, keys)` | Latest in-TTL values with timestamps |

`get_entity_features` applies the same TTL-mask semantics as the PIT join:
staler-than-TTL values come back `null` with the timestamp still reported.

## UI

- **Features tab (main nav)** — two sections:
  - *Entities*: entity list + detail ("features and agent context for
    {entity}") with feature views, training datasets on the entity, and
    candidate tables sharing the key columns ("register?" hints).
  - *Training Datasets*: list + detail (status, snapshot pins with per-pin
    liveness, generated SQL, loud build-report warnings, Cancel while
    building, Regenerate disabled when any pin is dead) and the **New
    Training Dataset wizard**: spine (table or SQL) → views + column
    subsets → leakage-safe preview via the exact generated SQL → output
    table → build.
- **Table page → Features tab**: registration card + freshness; on dataset
  output tables, a **Training Dataset Lineage** panel (spine, views, pins —
  model-to-data lineage).
- **Catalog listings**: `FV` badge + entity chip on registered tables.

## Implementation map

| Concern | File |
|---|---|
| Migrations (manual apply) | `docker/supabase/migrations/feature_store_registry.sql`, `feature_store_training_p2.sql` |
| Models | `models/features.py` |
| Repository | `core/features_repository.py` |
| Validation | `core/feature_validation.py` |
| Column bounds / freshness | `core/feature_column_bounds.py` |
| Property projection | `core/feature_projection.py` |
| PIT SQL generator | `core/feature_pit_sql.py` |
| Snapshot pinning | `core/feature_snapshot_pins.py` |
| Build runner (timeout/cancel) | `core/feature_build_runner.py` |
| Build orchestration | `core/feature_dataset_builder.py` |
| Pin protection | `core/feature_pin_protection.py`, `core/table_maintenance.py` |
| Entity context | `core/feature_context.py` |
| Routes | `api/routes/features.py`, `api/routes/feature_datasets.py` |
| Scheduler executor | `core/scheduler/executors.py` (`feature_dataset_build`) |
| MCP tools | `mcp_server/server.py` |
| Events | `core/event_types.py`, `core/event_publishers.py` |
| UI | `ui/src/components/features/`, `ui/src/components/catalog/features-tab.tsx` |
