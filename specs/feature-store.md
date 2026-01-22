# Feature Store Specification for Catalyst

## Executive Summary

This specification outlines the design for integrating a Feature Store into the Catalyst Data Platform, leveraging Apache Iceberg as the underlying storage layer. The Feature Store will provide a centralized repository for ML features with support for both online (low-latency) and offline (batch) serving, point-in-time correctness, feature versioning, and lineage tracking.

## Problem Statement

Organizations building ML/AI systems face several challenges:

1. **Feature Duplication**: Data scientists recreate the same features across projects
2. **Training-Serving Skew**: Features computed differently in training vs production
3. **Point-in-Time Leakage**: Training data accidentally includes future information
4. **Feature Discovery**: No central catalog of available features
5. **Consistency**: Multiple teams define conflicting versions of the same feature
6. **Operationalization**: Gap between notebook experiments and production pipelines

## Why Iceberg for Feature Storage

Iceberg provides unique capabilities that make it ideal for feature storage:

| Capability | Benefit for Feature Store |
|------------|---------------------------|
| Time Travel | Point-in-time queries for training data without leakage |
| Schema Evolution | Add new features without breaking existing pipelines |
| Partition Evolution | Optimize storage as access patterns change |
| ACID Transactions | Consistent feature updates across concurrent writes |
| Hidden Partitioning | Efficient entity-based lookups without partition column management |
| Snapshot Isolation | Reproducible training datasets |
| Metadata | Rich statistics for feature monitoring and drift detection |

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Catalyst UI                                     │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────────────────┐│
│  │Feature      │ │Feature      │ │Feature      │ │Monitoring &            ││
│  │Catalog      │ │Engineering  │ │Playground   │ │Drift Detection         ││
│  └─────────────┘ └─────────────┘ └─────────────┘ └─────────────────────────┘│
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           Feature Store API                                  │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────────────────┐│
│  │Registry     │ │Offline      │ │Online       │ │Materialization         ││
│  │Service      │ │Store        │ │Store        │ │Engine                  ││
│  └─────────────┘ └─────────────┘ └─────────────┘ └─────────────────────────┘│
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                    ┌─────────────────┼─────────────────┐
                    ▼                 ▼                 ▼
            ┌───────────────┐ ┌───────────────┐ ┌───────────────┐
            │ Iceberg       │ │ Valkey        │ │ PostgreSQL    │
            │ (Offline)     │ │ (Online Cache)│ │ (Registry)    │
            └───────────────┘ └───────────────┘ └───────────────┘
```

### Component Responsibilities

| Component | Responsibility |
|-----------|----------------|
| **Registry Service** | Feature metadata, schemas, ownership, versioning |
| **Offline Store** | Batch feature retrieval for training (Iceberg) |
| **Online Store** | Low-latency feature serving (Valkey) |
| **Materialization Engine** | Compute features from source data, sync to online store |

## Data Model

### Feature Store Namespace Convention

Features are organized using Catalyst's existing namespace hierarchy:

```
features.<domain>.<feature_group>
```

Examples:
- `features.customer.demographics`
- `features.customer.behavior`
- `features.product.embeddings`
- `features.transaction.aggregates`

### Core Entities

#### 1. Feature Group

A logical grouping of related features that share the same entity and are updated together.

```python
@dataclass
class FeatureGroup:
    name: str                          # e.g., "customer_demographics"
    domain: str                        # e.g., "customer"
    description: str
    entity_key: str                    # Primary key column (e.g., "customer_id")
    event_timestamp_column: str        # For point-in-time joins
    features: list[FeatureDefinition]
    source: FeatureSource              # Where raw data comes from
    owner: str                         # Team or user responsible
    tags: list[str]
    created_at: datetime
    updated_at: datetime
    version: int
    ttl_seconds: int | None            # For online store expiration
    online_enabled: bool               # Whether to materialize to online store
```

#### 2. Feature Definition

Individual feature metadata within a group.

```python
@dataclass
class FeatureDefinition:
    name: str                          # e.g., "total_purchases_30d"
    dtype: FeatureType                 # int64, float64, string, embedding, etc.
    description: str
    transform: str | None              # SQL or Polars expression
    default_value: Any                 # Used when feature is missing
    validation_rules: list[ValidationRule]
    tags: list[str]
    deprecated: bool
    deprecated_message: str | None
```

#### 3. Feature Source

Defines where raw data originates for feature computation.

```python
@dataclass
class FeatureSource:
    source_type: Literal["iceberg_table", "sql_query", "stream"]
    table_name: str | None             # For iceberg_table source
    query: str | None                  # For sql_query source
    stream_config: StreamConfig | None # For real-time features
```

#### 4. Feature View

A read-only projection combining features from multiple groups for a specific use case.

```python
@dataclass
class FeatureView:
    name: str                          # e.g., "fraud_detection_features"
    description: str
    feature_refs: list[FeatureRef]     # References to features from groups
    entity_key: str                    # Join key
    owner: str
    tags: list[str]
```

### Database Schema (PostgreSQL)

```sql
-- Feature Groups
CREATE TABLE feature_store.feature_groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    domain VARCHAR(100) NOT NULL,
    description TEXT,
    entity_key VARCHAR(255) NOT NULL,
    event_timestamp_column VARCHAR(255) NOT NULL,
    source_type VARCHAR(50) NOT NULL,
    source_config JSONB NOT NULL,
    owner VARCHAR(255),
    tags TEXT[],
    ttl_seconds INTEGER,
    online_enabled BOOLEAN DEFAULT false,
    iceberg_table VARCHAR(500) NOT NULL,  -- e.g., "features.customer.demographics"
    version INTEGER DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    created_by UUID REFERENCES users(id),
    UNIQUE(domain, name)
);

-- Feature Definitions
CREATE TABLE feature_store.features (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    feature_group_id UUID REFERENCES feature_store.feature_groups(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    dtype VARCHAR(50) NOT NULL,
    description TEXT,
    transform_expression TEXT,
    default_value JSONB,
    validation_rules JSONB,
    tags TEXT[],
    deprecated BOOLEAN DEFAULT false,
    deprecated_message TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(feature_group_id, name)
);

-- Feature Views
CREATE TABLE feature_store.feature_views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    entity_key VARCHAR(255) NOT NULL,
    feature_refs JSONB NOT NULL,  -- [{group: "x", features: ["a", "b"]}]
    owner VARCHAR(255),
    tags TEXT[],
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Materialization Jobs
CREATE TABLE feature_store.materialization_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    feature_group_id UUID REFERENCES feature_store.feature_groups(id),
    job_type VARCHAR(50) NOT NULL,  -- 'batch', 'streaming', 'backfill'
    status VARCHAR(50) NOT NULL,     -- 'pending', 'running', 'completed', 'failed'
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    rows_written BIGINT,
    error_message TEXT,
    config JSONB
);

-- Feature Statistics (for monitoring)
CREATE TABLE feature_store.feature_statistics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    feature_id UUID REFERENCES feature_store.features(id),
    computed_at TIMESTAMPTZ NOT NULL,
    time_window_start TIMESTAMPTZ,
    time_window_end TIMESTAMPTZ,
    row_count BIGINT,
    null_count BIGINT,
    distinct_count BIGINT,
    min_value JSONB,
    max_value JSONB,
    mean_value DOUBLE PRECISION,
    stddev_value DOUBLE PRECISION,
    percentiles JSONB,  -- {p50: x, p90: y, p99: z}
    histogram JSONB
);
```

### Iceberg Table Structure

Each feature group maps to an Iceberg table with the following conventions:

```
Table: features.{domain}.{feature_group_name}

Required Columns:
  - {entity_key}          -- e.g., customer_id (partition key)
  - event_timestamp       -- When the feature values were valid
  - created_timestamp     -- When the row was written

Feature Columns:
  - {feature_1}
  - {feature_2}
  - ...

Partitioning:
  - Hidden partition on entity_key (hash bucket)
  - Optional time partition on event_timestamp (daily/hourly)
```

Example:
```sql
CREATE TABLE features.customer.demographics (
    customer_id     STRING,
    event_timestamp TIMESTAMP,
    created_timestamp TIMESTAMP,
    -- Features
    age_bucket      STRING,
    tenure_days     INT,
    total_orders    BIGINT,
    avg_order_value DOUBLE,
    last_order_date DATE,
    preferred_category STRING
)
PARTITIONED BY (bucket(16, customer_id), days(event_timestamp))
```

## API Design

### Feature Registry API

#### Feature Groups

```
POST   /features/groups                    Create feature group
GET    /features/groups                    List feature groups
GET    /features/groups/{domain}/{name}    Get feature group details
PUT    /features/groups/{domain}/{name}    Update feature group
DELETE /features/groups/{domain}/{name}    Delete feature group
GET    /features/groups/{domain}/{name}/schema  Get Iceberg schema
GET    /features/groups/{domain}/{name}/stats   Get feature statistics
```

#### Features

```
POST   /features/groups/{domain}/{name}/features        Add feature to group
GET    /features/groups/{domain}/{name}/features        List features in group
PUT    /features/groups/{domain}/{name}/features/{f}    Update feature
DELETE /features/groups/{domain}/{name}/features/{f}    Remove feature
POST   /features/groups/{domain}/{name}/features/{f}/deprecate  Deprecate feature
```

#### Feature Views

```
POST   /features/views              Create feature view
GET    /features/views              List feature views
GET    /features/views/{name}       Get feature view
PUT    /features/views/{name}       Update feature view
DELETE /features/views/{name}       Delete feature view
```

### Offline Store API (Batch Retrieval)

```python
# Get historical features for training
POST /features/offline/historical
{
    "feature_refs": [
        "customer.demographics:age_bucket",
        "customer.demographics:tenure_days",
        "customer.behavior:purchase_count_30d"
    ],
    "entity_df": {
        "customer_id": ["c1", "c2", "c3"],
        "event_timestamp": ["2024-01-15", "2024-01-15", "2024-01-15"]
    },
    # OR
    "entity_source": "training.datasets.fraud_labels",

    "point_in_time": true,  # Enable time-travel for training correctness
    "ttl_seconds": 86400    # Only use features within 24h of event_timestamp
}

Response:
{
    "schema": [...],
    "data": {
        "customer_id": ["c1", "c2", "c3"],
        "event_timestamp": [...],
        "age_bucket": ["25-34", "35-44", "25-34"],
        "tenure_days": [365, 730, 180],
        "purchase_count_30d": [5, 12, 2]
    },
    "row_count": 3,
    "feature_freshness": {
        "customer.demographics": "2024-01-14T10:30:00Z",
        "customer.behavior": "2024-01-15T08:00:00Z"
    }
}
```

```python
# Get latest features (no time constraint)
POST /features/offline/latest
{
    "feature_refs": ["customer.demographics:*"],  # Wildcard for all features
    "entity_keys": ["c1", "c2", "c3"]
}
```

### Online Store API (Low-Latency Serving)

```python
# Get features for real-time inference
POST /features/online/get
{
    "feature_view": "fraud_detection_features",
    "entity_keys": {
        "customer_id": "c123"
    }
}

Response:
{
    "features": {
        "age_bucket": "25-34",
        "tenure_days": 365,
        "purchase_count_30d": 5,
        "avg_transaction_amount": 127.50
    },
    "event_timestamp": "2024-01-15T10:30:00Z",
    "metadata": {
        "freshness_ms": 3500
    }
}

# Batch online retrieval
POST /features/online/batch
{
    "feature_view": "fraud_detection_features",
    "entity_keys": [
        {"customer_id": "c1"},
        {"customer_id": "c2"},
        {"customer_id": "c3"}
    ]
}
```

### Materialization API

```python
# Trigger batch materialization
POST /features/materialize
{
    "feature_group": "customer.demographics",
    "mode": "incremental",  # or "full"
    "start_time": "2024-01-01T00:00:00Z",
    "end_time": "2024-01-15T00:00:00Z",
    "target": "both"  # "offline", "online", or "both"
}

# Get materialization job status
GET /features/materialize/jobs/{job_id}

# List recent materialization jobs
GET /features/materialize/jobs?feature_group=customer.demographics&limit=10
```

### Python SDK

```python
from catalyst import FeatureStore

fs = FeatureStore(url="http://192.168.1.18:8000")

# Define a feature group
customer_features = fs.create_feature_group(
    name="demographics",
    domain="customer",
    entity_key="customer_id",
    event_timestamp_column="event_timestamp",
    source=fs.IcebergSource(table="raw.customers.profiles"),
    features=[
        fs.Feature("age_bucket", dtype="string", transform="age_bucket(age)"),
        fs.Feature("tenure_days", dtype="int64", transform="datediff(current_date(), signup_date)"),
        fs.Feature("total_orders", dtype="int64"),
    ],
    online_enabled=True,
    ttl_seconds=86400
)

# Register features
fs.apply(customer_features)

# Get training data with point-in-time correctness
training_df = fs.get_historical_features(
    feature_refs=[
        "customer.demographics:age_bucket",
        "customer.demographics:tenure_days",
        "customer.behavior:purchase_count_30d",
    ],
    entity_df=labels_df,  # DataFrame with customer_id and event_timestamp
    point_in_time=True
)

# Get online features for inference
features = fs.get_online_features(
    feature_view="fraud_detection",
    entity_keys={"customer_id": "c123"}
)
```

## Point-in-Time Join Implementation

The key differentiator for ML feature stores is point-in-time correctness. Here's how Catalyst implements this using Iceberg's time-travel:

### Algorithm

```python
def get_historical_features(
    entity_df: pl.DataFrame,
    feature_refs: list[str],
    ttl_seconds: int | None = None
) -> pl.DataFrame:
    """
    Perform point-in-time join using Iceberg snapshots.

    For each entity row, retrieve features as they existed at event_timestamp,
    ensuring no future data leakage into training data.
    """
    result = entity_df.clone()

    for feature_group, features in group_features_by_group(feature_refs):
        # Get the Iceberg table
        table = catalog.load_table(feature_group.iceberg_table)

        # For each unique event_timestamp in entity_df, find the appropriate snapshot
        # This uses Iceberg's snapshot-at-timestamp capability
        for event_ts in entity_df["event_timestamp"].unique():
            # Find latest snapshot before event_timestamp
            snapshot = table.snapshot_at_timestamp(event_ts)

            # Read features from that snapshot
            features_df = read_iceberg_snapshot(table, snapshot)

            # Apply TTL filter if specified
            if ttl_seconds:
                features_df = features_df.filter(
                    pl.col("event_timestamp") >= event_ts - timedelta(seconds=ttl_seconds)
                )

            # Get latest feature values per entity before event_timestamp
            features_df = (
                features_df
                .filter(pl.col("event_timestamp") <= event_ts)
                .sort("event_timestamp", descending=True)
                .group_by(feature_group.entity_key)
                .first()
            )

            # Join with entity_df
            result = result.join(
                features_df.select([feature_group.entity_key] + features),
                on=feature_group.entity_key,
                how="left"
            )

    return result
```

### Optimized Implementation with DuckDB

```sql
-- Efficient point-in-time join using window functions
WITH entity_features AS (
    SELECT
        e.customer_id,
        e.event_timestamp,
        f.age_bucket,
        f.tenure_days,
        f.event_timestamp as feature_timestamp,
        ROW_NUMBER() OVER (
            PARTITION BY e.customer_id, e.event_timestamp
            ORDER BY f.event_timestamp DESC
        ) as rn
    FROM entity_df e
    LEFT JOIN features.customer.demographics f
        ON e.customer_id = f.customer_id
        AND f.event_timestamp <= e.event_timestamp
        AND f.event_timestamp >= e.event_timestamp - INTERVAL '24 hours'  -- TTL
)
SELECT
    customer_id,
    event_timestamp,
    age_bucket,
    tenure_days
FROM entity_features
WHERE rn = 1;
```

## Online Store Implementation

### Architecture Options

| Option | Latency | Throughput | Cost | Complexity |
|--------|---------|------------|------|------------|
| **Valkey** | <1ms | High | Medium | Low |
| **DragonflyDB** | <1ms | Very High | Medium | Low |
| **DynamoDB** | 1-5ms | Very High | High | Medium |
| **Iceberg + Cache** | 10-50ms | Medium | Low | Medium |

### Recommended: Valkey

[Valkey](https://valkey.io/) is an open-source, Linux Foundation-hosted fork of Redis that maintains full API and protocol compatibility. It was created in 2024 after Redis changed to a more restrictive license. Valkey provides:

- **Full Redis API compatibility** - Existing Redis clients (like `redis-py`) work unchanged
- **Open-source license** (BSD-3) - No licensing concerns for production use
- **Active community** - Backed by AWS, Google, Oracle, Ericsson, and others
- **Drop-in replacement** - Can migrate from Redis with no code changes

For low-latency serving, use Valkey as the online store with the following key structure:

```
Key: fs:{feature_view}:{entity_key_value}
Value: JSON or MessagePack encoded feature values

Example:
Key: fs:fraud_detection:customer_123
Value: {
    "age_bucket": "25-34",
    "tenure_days": 365,
    "purchase_count_30d": 5,
    "_ts": 1705312200  # event_timestamp as unix epoch
}
TTL: Configured per feature group (e.g., 86400 seconds)
```

### Materialization Pipeline

```python
async def materialize_to_online_store(
    feature_group: FeatureGroup,
    mode: Literal["incremental", "full"]
):
    """Sync features from Iceberg (offline) to Valkey (online)."""

    table = catalog.load_table(feature_group.iceberg_table)

    if mode == "incremental":
        # Only process new snapshots since last materialization
        last_job = get_last_successful_job(feature_group.id)
        scan = table.scan(snapshot_id_start=last_job.snapshot_id)
    else:
        # Full refresh
        scan = table.scan()

    # Get latest features per entity
    df = scan.to_polars()
    latest_features = (
        df
        .sort("event_timestamp", descending=True)
        .group_by(feature_group.entity_key)
        .first()
    )

    # Write to Valkey in batches
    valkey = get_valkey_client()
    pipeline = valkey.pipeline()

    for row in latest_features.iter_rows(named=True):
        key = f"fs:{feature_group.domain}.{feature_group.name}:{row[feature_group.entity_key]}"
        value = serialize_features(row, feature_group.features)

        if feature_group.ttl_seconds:
            pipeline.setex(key, feature_group.ttl_seconds, value)
        else:
            pipeline.set(key, value)

        if len(pipeline) >= 1000:
            await pipeline.execute()
            pipeline = valkey.pipeline()

    await pipeline.execute()
```

## UI Integration

### Feature Store Tab

Add a new "Features" tab to the main workload bar in the Catalyst UI.

```
┌───────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ BI │ Notebook │ Features │  │ Logs │ ● API │ ☀ │
└───────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### Feature Catalog View

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Feature Catalog                                      [+ New Feature Group]  │
├─────────────────────────────────────────────────────────────────────────────┤
│ Search features...                    Domain: [All ▼] Tags: [All ▼]        │
├──────────────────────────────┬──────────────────────────────────────────────┤
│                              │                                              │
│  ▼ customer                  │  customer.demographics                       │
│    ├─ demographics (12)      │  ────────────────────────────────────────   │
│    ├─ behavior (8)           │  Owner: data-engineering                     │
│    └─ embeddings (3)         │  Entity: customer_id                         │
│                              │  Updated: 2 hours ago                        │
│  ▼ product                   │  Online: ✓ Enabled                           │
│    ├─ attributes (15)        │                                              │
│    └─ embeddings (1)         │  Features (12):                              │
│                              │  ┌────────────────┬────────┬───────────────┐ │
│  ▼ transaction               │  │ Name           │ Type   │ Description   │ │
│    └─ aggregates (20)        │  ├────────────────┼────────┼───────────────┤ │
│                              │  │ age_bucket     │ string │ Age range     │ │
│                              │  │ tenure_days    │ int64  │ Days since... │ │
│                              │  │ total_orders   │ int64  │ Lifetime...   │ │
│                              │  │ avg_order_value│ float64│ Average...    │ │
│                              │  └────────────────┴────────┴───────────────┘ │
│                              │                                              │
│                              │  [Edit] [Materialize] [View Stats] [Delete] │
└──────────────────────────────┴──────────────────────────────────────────────┘
```

### Feature Engineering View

Visual interface for defining feature transformations:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Feature Engineering: customer.behavior                                      │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Source Table: raw.customers.transactions                                   │
│  Entity Key: customer_id                                                    │
│  Timestamp: transaction_date                                                │
│                                                                             │
│  ┌─ Transformations ────────────────────────────────────────────────────┐   │
│  │                                                                      │   │
│  │  ┌──────────────────────┐    ┌──────────────────────┐               │   │
│  │  │ purchase_count_30d   │    │ avg_basket_size_7d   │               │   │
│  │  │ ──────────────────── │    │ ──────────────────── │               │   │
│  │  │ COUNT(*) OVER (      │    │ AVG(basket_size)     │               │   │
│  │  │   PARTITION BY       │    │   OVER (PARTITION BY │               │   │
│  │  │   customer_id        │    │   customer_id        │               │   │
│  │  │   ORDER BY date      │    │   ORDER BY date      │               │   │
│  │  │   RANGE BETWEEN      │    │   RANGE BETWEEN      │               │   │
│  │  │   30 DAYS PRECEDING  │    │   7 DAYS PRECEDING   │               │   │
│  │  │   AND CURRENT ROW)   │    │   AND CURRENT ROW)   │               │   │
│  │  └──────────────────────┘    └──────────────────────┘               │   │
│  │                                          [+ Add Feature]             │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  Preview (sample of 100 rows):                                              │
│  ┌─────────────┬──────────────────┬───────────────────┬─────────────────┐   │
│  │ customer_id │ purchase_count_30d│ avg_basket_size_7d│ event_timestamp │   │
│  ├─────────────┼──────────────────┼───────────────────┼─────────────────┤   │
│  │ c001        │ 5                │ 127.50            │ 2024-01-15      │   │
│  │ c002        │ 12               │ 89.25             │ 2024-01-15      │   │
│  └─────────────┴──────────────────┴───────────────────┴─────────────────┘   │
│                                                                             │
│  [Cancel]                                          [Save] [Save & Materialize]│
└─────────────────────────────────────────────────────────────────────────────┘
```

### Feature Playground

Interactive feature retrieval for exploration and debugging:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Feature Playground                                                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Mode: ○ Online (real-time)  ● Offline (historical)                        │
│                                                                             │
│  Feature View: [fraud_detection_features ▼]                                │
│                                                                             │
│  Entity Keys:                               │  Event Timestamps:            │
│  ┌────────────────────────────────────────┐ │  ┌──────────────────────────┐ │
│  │ customer_id                            │ │  │ event_timestamp          │ │
│  │ ─────────────                          │ │  │ ───────────────          │ │
│  │ c001                                   │ │  │ 2024-01-15 10:30:00      │ │
│  │ c002                                   │ │  │ 2024-01-15 10:30:00      │ │
│  │ c003                                   │ │  │ 2024-01-14 09:00:00      │ │
│  └────────────────────────────────────────┘ │  └──────────────────────────┘ │
│                                                                             │
│  Options: ☑ Point-in-time correctness  TTL: [24 hours ▼]                   │
│                                                                             │
│  [Fetch Features]                                                           │
│                                                                             │
│  Results:                                                                   │
│  ┌─────────────┬──────────────┬────────────┬──────────────┬───────────────┐ │
│  │ customer_id │ age_bucket   │tenure_days │purchase_30d  │ event_ts      │ │
│  ├─────────────┼──────────────┼────────────┼──────────────┼───────────────┤ │
│  │ c001        │ 25-34        │ 365        │ 5            │ 2024-01-15    │ │
│  │ c002        │ 35-44        │ 730        │ 12           │ 2024-01-15    │ │
│  │ c003        │ 18-24        │ 90         │ 2            │ 2024-01-14    │ │
│  └─────────────┴──────────────┴────────────┴──────────────┴───────────────┘ │
│                                                                             │
│  [Export CSV] [Copy Python Code] [Copy SQL]                                │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Feature Monitoring Dashboard

Track feature health and detect drift:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ Feature Monitoring: customer.demographics                                   │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Health Score: 94%  ████████████████████░░░                                │
│                                                                             │
│  ┌─ Freshness ───────────────────┐  ┌─ Data Quality ──────────────────────┐│
│  │                               │  │                                     ││
│  │  Last Updated: 2 hours ago    │  │  Null Rate:  2.3% (target: <5%)    ││
│  │  Update Frequency: Hourly     │  │  Distinct:   1.2M entities          ││
│  │  Lag: ████████░░ 2h behind    │  │  Freshness:  98% within TTL         ││
│  │                               │  │                                     ││
│  └───────────────────────────────┘  └─────────────────────────────────────┘│
│                                                                             │
│  ┌─ Feature Drift (last 7 days) ───────────────────────────────────────────┐│
│  │                                                                         ││
│  │  age_bucket      ████████████████████░░░░░░░░░░  No drift detected     ││
│  │  tenure_days     ████████████████████████████░░  Minor drift (0.8σ)    ││
│  │  total_orders    ████████████████░░░░░░░░░░░░░░  ⚠ Drift detected (2.1σ)││
│  │  avg_order_value ████████████████████████░░░░░░  Minor drift (1.1σ)    ││
│  │                                                                         ││
│  └─────────────────────────────────────────────────────────────────────────┘│
│                                                                             │
│  ┌─ Distribution: total_orders (drift detected) ───────────────────────────┐│
│  │                                                                         ││
│  │  Reference (training)          Current (serving)                        ││
│  │  ▁▂▄▆█▇▅▃▂▁                   ▁▁▃▅▇█▆▄▃▂                              ││
│  │                                                                         ││
│  │  Mean: 15.2 → 18.7 (+23%)     Median: 12 → 15 (+25%)                   ││
│  │                                                                         ││
│  └─────────────────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────────────────┘
```

## Implementation Phases

### Phase 1: Core Feature Registry (2-3 weeks)

**Goal**: Establish feature metadata management and basic offline store.

**Deliverables**:
- [ ] Database schema for feature registry (PostgreSQL)
- [ ] Feature group and feature CRUD API endpoints
- [ ] Integration with existing Iceberg catalog for storage
- [ ] Basic UI for feature catalog browsing
- [ ] Feature definition validation

**Files to Create/Modify**:
```
api/routes/features.py              # Feature registry endpoints
core/feature_repository.py          # Feature metadata data access
models/features.py                   # Pydantic models
docker/postgres/init/06-feature-store-schema.sql
ui/src/app/features/page.tsx        # Feature catalog page
ui/src/components/features/         # UI components
ui/src/lib/features-api.ts          # API client
```

### Phase 2: Offline Store & Historical Retrieval (2-3 weeks)

**Goal**: Enable point-in-time feature retrieval for training.

**Deliverables**:
- [ ] Historical feature retrieval API with point-in-time joins
- [ ] TTL-based feature filtering
- [ ] Feature view creation and management
- [ ] Integration with existing DuckDB query engine
- [ ] Export to Polars/Pandas DataFrame
- [ ] Feature playground UI

**Files to Create/Modify**:
```
api/routes/features_offline.py      # Offline store endpoints
core/feature_offline_store.py       # Point-in-time join logic
ui/src/components/features/feature-playground.tsx
```

### Phase 3: Feature Engineering UI (2 weeks)

**Goal**: Visual interface for defining feature transformations.

**Deliverables**:
- [ ] Feature transformation builder (SQL-based)
- [ ] Preview feature computations before saving
- [ ] Integration with existing Polars wrangling module
- [ ] Feature validation rules UI
- [ ] Bulk feature import from SQL

**Files to Create/Modify**:
```
ui/src/components/features/feature-engineering.tsx
ui/src/components/features/transformation-builder.tsx
core/feature_transforms.py          # Transform validation and execution
```

### Phase 4: Online Store & Materialization (2-3 weeks)

**Goal**: Low-latency feature serving for production inference.

**Deliverables**:
- [ ] Valkey integration for online store
- [ ] Materialization pipeline (batch and incremental)
- [ ] Online feature retrieval API
- [ ] Materialization job management UI
- [ ] TTL and cache invalidation

**Files to Create/Modify**:
```
api/routes/features_online.py       # Online store endpoints
api/routes/features_materialize.py  # Materialization endpoints
core/feature_online_store.py        # Valkey client wrapper
core/feature_materialization.py     # Sync logic
docker-compose.yml                  # Add Valkey service
```

### Phase 5: Monitoring & Drift Detection (2 weeks)

**Goal**: Production observability for feature health.

**Deliverables**:
- [ ] Feature statistics collection job
- [ ] Drift detection algorithms (PSI, KL divergence)
- [ ] Alerting on significant drift
- [ ] Monitoring dashboard UI
- [ ] Integration with Prometheus/Grafana

**Files to Create/Modify**:
```
api/routes/features_monitoring.py   # Monitoring endpoints
core/feature_statistics.py          # Stats computation
core/feature_drift.py               # Drift detection
ui/src/components/features/feature-monitoring.tsx
docker/grafana/provisioning/dashboards/features.json
```

### Phase 6: Python SDK & Notebook Integration (1-2 weeks)

**Goal**: Seamless developer experience for data scientists.

**Deliverables**:
- [ ] `catalyst-features` Python package
- [ ] Integration with existing notebook environment
- [ ] Code snippets for common operations
- [ ] Documentation and examples

**Files to Create/Modify**:
```
sdk/catalyst_features/              # Python SDK package
sdk/setup.py
api/notebook/feature_helpers.py     # Notebook helper functions
docs/feature-store-guide.md
```

## Technical Considerations

### Performance

1. **Partition Pruning**: Feature tables are partitioned by entity key hash and time to enable efficient lookups
2. **Predicate Pushdown**: Iceberg's metadata filtering avoids reading unnecessary data files
3. **Caching**: DuckDB caches Arrow tables in memory for repeated queries
4. **Batch Operations**: Online store writes use Valkey pipelines for throughput

### Scalability

1. **Horizontal Scaling**: Online store uses Valkey Cluster for high throughput
2. **Materialization Parallelism**: Jobs can run concurrently for different feature groups
3. **Storage Tiering**: Old feature versions can be archived to cheaper storage tiers

### Consistency

1. **Eventual Consistency**: Online store may lag behind offline store by materialization interval
2. **Read-Your-Writes**: Feature writes to offline store are immediately consistent
3. **Snapshot Isolation**: Historical queries use Iceberg snapshots for consistency

### Security

1. **Row-Level Security**: Feature access controlled by entity key patterns (future)
2. **Column-Level Security**: Sensitive features can be masked based on role (future)
3. **Audit Logging**: All feature retrievals logged for compliance

## Integration with Existing Catalyst Features

| Existing Feature | Integration Point |
|------------------|-------------------|
| **Catalog** | Feature groups appear as tables in catalog under `features.*` namespace |
| **Query** | SQL queries can join feature tables with other data |
| **Wrangling** | Feature transforms can use Polars operations |
| **BI** | Dashboards can visualize feature statistics and drift |
| **Notebook** | Helper functions for feature retrieval in notebooks |
| **Gists** | Save and share feature engineering SQL snippets |

## Success Metrics

| Metric | Target |
|--------|--------|
| Feature retrieval latency (online) | < 10ms p99 |
| Feature retrieval latency (offline, 1M rows) | < 30 seconds |
| Point-in-time join correctness | 100% (no leakage) |
| Feature freshness SLA | Within 1 hour of source |
| Feature adoption | 80% of ML models use feature store |

## Appendix: Example Feature Definitions

### Customer Demographics

```python
customer_demographics = fs.FeatureGroup(
    name="demographics",
    domain="customer",
    entity_key="customer_id",
    event_timestamp_column="updated_at",
    source=fs.IcebergSource(table="raw.customers.profiles"),
    features=[
        fs.Feature(
            name="age_bucket",
            dtype="string",
            transform="CASE WHEN age < 18 THEN 'under_18' WHEN age < 25 THEN '18-24' WHEN age < 35 THEN '25-34' WHEN age < 45 THEN '35-44' WHEN age < 55 THEN '45-54' WHEN age < 65 THEN '55-64' ELSE '65+' END",
            description="Age range bucket"
        ),
        fs.Feature(
            name="tenure_days",
            dtype="int64",
            transform="DATE_DIFF('day', signup_date, CURRENT_DATE)",
            description="Days since customer signup"
        ),
        fs.Feature(
            name="is_premium",
            dtype="boolean",
            transform="subscription_tier IN ('gold', 'platinum')",
            description="Whether customer has premium subscription"
        ),
    ],
    online_enabled=True,
    ttl_seconds=86400
)
```

### Transaction Aggregates

```python
transaction_aggregates = fs.FeatureGroup(
    name="aggregates",
    domain="transaction",
    entity_key="customer_id",
    event_timestamp_column="computed_at",
    source=fs.SqlSource(query="""
        SELECT
            customer_id,
            CURRENT_TIMESTAMP as computed_at,
            COUNT(*) FILTER (WHERE transaction_date >= CURRENT_DATE - INTERVAL '30 days') as purchase_count_30d,
            COUNT(*) FILTER (WHERE transaction_date >= CURRENT_DATE - INTERVAL '7 days') as purchase_count_7d,
            AVG(amount) FILTER (WHERE transaction_date >= CURRENT_DATE - INTERVAL '30 days') as avg_purchase_amount_30d,
            MAX(amount) as max_purchase_amount,
            SUM(amount) as lifetime_value
        FROM raw.transactions.orders
        GROUP BY customer_id
    """),
    features=[
        fs.Feature("purchase_count_30d", dtype="int64", description="Purchases in last 30 days"),
        fs.Feature("purchase_count_7d", dtype="int64", description="Purchases in last 7 days"),
        fs.Feature("avg_purchase_amount_30d", dtype="float64", description="Average purchase in last 30 days"),
        fs.Feature("max_purchase_amount", dtype="float64", description="Maximum purchase amount ever"),
        fs.Feature("lifetime_value", dtype="float64", description="Total lifetime spend"),
    ],
    online_enabled=True,
    ttl_seconds=3600  # Update hourly
)
```

### Product Embeddings

```python
product_embeddings = fs.FeatureGroup(
    name="embeddings",
    domain="product",
    entity_key="product_id",
    event_timestamp_column="generated_at",
    source=fs.IcebergSource(table="ml.products.embeddings"),
    features=[
        fs.Feature(
            name="description_embedding",
            dtype="array<float64>",
            description="768-dim BERT embedding of product description"
        ),
        fs.Feature(
            name="image_embedding",
            dtype="array<float64>",
            description="2048-dim ResNet embedding of product image"
        ),
    ],
    online_enabled=True,
    ttl_seconds=604800  # Weekly update
)
```

## References

1. [Feast Feature Store](https://feast.dev/) - Open-source feature store
2. [Tecton Feature Platform](https://www.tecton.ai/) - Enterprise feature platform
3. [Hopsworks Feature Store](https://www.hopsworks.ai/) - Feature store with Iceberg support
4. [Apache Iceberg Time Travel](https://iceberg.apache.org/docs/latest/spark-queries/#time-travel)
5. [ML Feature Store Design Patterns](https://www.featurestore.org/)
6. [Valkey](https://valkey.io/) - Open-source in-memory data store (Redis fork under Linux Foundation)
