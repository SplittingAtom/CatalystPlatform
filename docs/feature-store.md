# Feature Store (Features)

An offline feature store built as a **thin registry over Iceberg tables you
already own** — no new storage, no data copies. Spec: "Feature Store — Offline
Registry over Iceberg Tables" (Hadron 3f95f4fa, v0.2). P1 (registry) is live;
P2 adds training datasets (point-in-time ASOF joins with snapshot pinning),
P3 adds discovery/MCP surfaces.

## Concepts

- **Entity** — a named join key with a description. Composite (multi-column,
  ordered) keys are first-class, e.g. `trip_location = [vendor_id,
  pulocation_id]`.
- **Feature View** — an annotation on an existing Iceberg table designating
  columns as features for one entity, with an event-time column and an
  optional TTL (max staleness at join time).
- **Training Dataset** (P2) — a materialized, reproducible point-in-time join
  executed by DuckDB `ASOF JOIN` with every source pinned to an Iceberg
  snapshot.

## API

Registry endpoints live under `/features` (also mounted at
`/api/v1/features`), GBAC module `features`:

```
POST   /features/entities              GET  /features/entities
GET    /features/entities/{name}       DELETE /features/entities/{name}
POST   /features/views                 GET  /features/views?entity=&table=
GET    /features/views/{name}?include_freshness=true
PATCH  /features/views/{name}          DELETE /features/views/{name}
GET    /features/badges                # table → (view, entity) map for listings
```

Validation philosophy (spec D2/D3): **hard errors only for correctness
breakers** — table missing, key/event-time/feature columns missing,
non-timestamp event time. Everything else is a structured warning in the
response (`static_event_time`, `ttl_on_static_table`, `feature_overlaps_key`),
never a block. When the event time looks static (dimension table), no TTL
default is applied — set a `valid_from`-style column instead.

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

Registry mutations emit `feature.entity.created` and
`feature.view.created|updated|deleted` on the `events:features` stream
(standard envelope, module `features`), which the event-log drain persists to
`catalyst.system.events`.

## UI

- **Features** tab (main nav): entity list + detail, New Entity dialog with an
  ordered multi-column key picker (composite keys).
- **Table page → Features tab**: registration card (entity chip, ordered keys,
  event time, TTL, feature columns, freshness badge), register/unregister.
- **Catalog listings**: `FV` badge + entity chip on registered tables.

## Implementation map

| Concern | File |
|---|---|
| Migration (manual apply) | `docker/supabase/migrations/feature_store_registry.sql` |
| Models | `models/features.py` |
| Repository | `core/features_repository.py` |
| Validation | `core/feature_validation.py` |
| Column bounds / freshness | `core/feature_column_bounds.py` |
| Property projection | `core/feature_projection.py` |
| Routes | `api/routes/features.py` |
| Events | `core/event_types.py`, `core/event_publishers.py` |
| UI | `ui/src/components/features/`, `ui/src/components/catalog/features-tab.tsx` |
