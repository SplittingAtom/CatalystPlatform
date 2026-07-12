# Catalyst Neutron

**The self-healing Iceberg catalog with tier-based storage routing.**
*Enterprise power, startup simplicity.*

---

## What is Neutron?

Catalyst Neutron is the open-source Iceberg catalog at the heart of the Catalyst AI Datalake. Like the subatomic particle that triggers a chain reaction, Neutron activates your entire lakehouse — connecting compute engines, storage tiers, and data consumers through a single, intelligent catalog.

Neutron is a full implementation of the Apache Iceberg REST Catalog specification, extended with capabilities no other catalog offers: self-healing health checks, automatic tier-based storage routing, and zero-config credential resolution.

---

## Why "Neutron"?

Catalyst is built by Splitting Atom. In nuclear physics, a neutron strikes the nucleus and starts a chain reaction — releasing enormous energy from a single event. That's exactly what Neutron does for your data:

- **One catalog load** cascades to Rust Flight, Python, Trino, and BI tools — all working seamlessly
- **Neutral by design** — open spec, no vendor lock-in, works with any Iceberg client
- **Small but powerful** — lightweight footprint, massive impact
- **Chain reaction** — connect once, query everywhere

---

## Five Pillars

### 1. Self-Healing Catalog

No more broken tables at 3 AM.

Neutron continuously monitors your Iceberg catalog with automated health checks across five dimensions:

| Check | What It Detects |
|-------|-----------------|
| **Database** | Connection failures, schema drift |
| **S3 Buckets** | Unreachable endpoints, credential expiry |
| **Namespaces** | Orphaned or inconsistent metadata |
| **Tables** | Missing Parquet files, corrupt snapshots |
| **Snapshots** | Integrity violations, dangling references |

When issues are found, Neutron can **auto-repair** them — with full dry-run support so you can preview fixes before applying. Every repair is logged to an immutable audit trail.

Scheduled checks run daily at 2:00 AM. Manual checks can be triggered anytime via API.

### 2. Tier-Based Storage Routing

**The only Iceberg catalog that understands your data lifecycle.**

Neutron automatically routes tables to the right S3 bucket based on the namespace's quality tier:

```
bronze namespace  →  catalystbronze bucket   (raw, unprocessed)
silver namespace  →  catalystsilver bucket   (cleaned, validated)
gold namespace    →  catalyst bucket         (aggregated, business-ready)
```

Each bucket has its own credentials, endpoints, and storage class — enabling:

- **Cost optimization** — archive raw data on cheaper storage
- **Data governance** — separate credentials per tier
- **Compliance** — data residency by quality level
- **Security** — blast radius containment per bucket

No other catalog — Hive Metastore, AWS Glue, Nessie, Polaris, or Unity Catalog — offers automatic tier-based routing.

### 3. Zero-Config Credential Resolution

Load a table, get credentials back. That's it.

When any client (Rust Flight, iceberg-rust, Trino, Spark) calls `GET /v1/catalyst/namespaces/{ns}/tables/{table}`, Neutron resolves the correct S3 credentials from the `storage_buckets` table and returns them in the response:

```json
{
  "metadata": { "..." },
  "config": {
    "s3.endpoint": "http://minio:9000",
    "s3.access-key-id": "auto-resolved",
    "s3.secret-access-key": "auto-resolved"
  }
}
```

No credential files. No environment variables per engine. No manual bucket mapping. Neutron handles it.

### 4. 30-Minute Deployment

```bash
docker compose up -d
```

That's the entire deployment. No Kubernetes. No Hadoop. No six-figure license.

| | Catalyst Neutron | AWS Glue | Hive Metastore | Nessie | Polaris |
|---|---|---|---|---|---|
| **Setup time** | 30 minutes | Hours (+ AWS account) | Hours | 1 hour | 1 hour |
| **Min resources** | 4 GB RAM | Managed | 8 GB+ RAM | 2 GB RAM | 4 GB RAM |
| **License cost** | $0 | Pay-per-use | $0 | $0 | $0 |
| **Self-hosted** | Native | No | Yes | Yes | Yes |
| **Tier routing** | Yes | No | No | No | No |
| **Self-healing** | Yes | No | No | No | No |
| **Audit trail** | Yes | CloudTrail | No | Git log | Limited |
| **Multi-bucket** | Yes | No | No | No | No |

### 5. Open Iceberg REST Catalog

Neutron implements the Apache Iceberg REST Catalog specification for the
core catalog surface, verified continuously by a conformance suite
(`tests/conformance/`) that drives a real PyIceberg `RestCatalog` client
against the server. Standard clients connect without workarounds:

- **iceberg-rust** (Rust Flight data plane)
- **PyIceberg** (Python) — including `credential=` OAuth bootstrap
- **Trino** / **Spark** / **Flink**
- **DuckDB** with Iceberg extension

**Supported spec surface** (conformance-tested):
- Config discovery (`/v1/config`, public, advertises prefix + endpoints)
- Namespace CRUD, table create/load/commit/rename/drop (incl. `purgeRequested`)
- `registerTable`, multi-table `transactions/commit` (atomic within one
  tier catalog; cross-catalog rejected with 400)
- Spec-shaped error envelope on every `/v1/*` error
- Complex/parameterized types (decimal, fixed, uuid, time, timestamptz,
  struct/list/map) and sort orders, serialized by PyIceberg's own models
- Spec-legal UTF-8 identifiers (lowercase-only discipline available as
  opt-in strict mode)
- OAuth2 `client_credentials` shim (deprecated by the spec; kept for
  engines that bootstrap with `credential=`)

**Known exclusions** (not in the spec surface yet):
- Scan planning responses are not spec-shaped (no target engine calls
  them; rebuilt as part of distributed query work)
- `unregisterTable` and the functions endpoints (near-zero engine demand)
- v3 *write* path: PyIceberg 0.11.x cannot create v3 tables
  (apache/iceberg-python#1551); v3 metadata reads/serialization work,
  and `format-version=3` requests fail with a clear 400 behind the
  `iceberg_v3_writes` flag
- Credential vending v2 (`X-Iceberg-Access-Delegation` header gating,
  `storage-credentials` shape) — planned Phase 4

Neutron extends the spec with:
- JWT authentication on all endpoints
- Valkey-backed metadata caching (30-second TTL)
- Snapshot mode filtering for reduced payload sizes
- Full CORS support for browser-based clients

---

## Complete Catalog Capabilities

### Table Lifecycle

| Capability | Status |
|-----------|--------|
| Create / Drop tables | Supported |
| Schema evolution (add, drop, rename, reorder, widen) | Supported |
| 7 partition transforms (identity, year, month, day, hour, bucket, truncate) | Supported |
| Partition evolution | Supported |
| Hidden partitioning | Supported |
| Row-level deletes and filtered overwrites | Supported |
| Time travel (by snapshot ID or timestamp) | Supported |
| Snapshot rollback with history preservation | Supported |

### Operations & Governance

| Capability | Status |
|-----------|--------|
| Comprehensive audit logging (every operation) | Supported |
| Prometheus metrics integration | Supported |
| Health monitoring with auto-repair | Supported |
| Scheduled daily health checks | Supported |
| Backup and restore | Supported |
| Two-database architecture (BYO catalog) | Supported |
| Group-based access control (GBAC) | Supported |

---

## Architecture

```
                    Clients (UI, Python, Rust, Trino, Spark)
                              │
                    ┌─────────┴─────────┐
                    │  Catalyst Neutron  │
                    │  REST Catalog API  │
                    │  /v1/catalyst/*    │
                    └─────────┬─────────┘
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
        ┌──────────┐   ┌──────────┐   ┌──────────┐
        │ Iceberg  │   │ Storage  │   │  Health   │
        │ Catalog  │   │ Buckets  │   │  Monitor  │
        │   DB     │   │  Table   │   │  + Repair │
        │ (5432)   │   │ (5433)   │   │           │
        └──────────┘   └──────────┘   └──────────┘
              │               │
              │         ┌─────┴─────┐─────────┐
              │         ▼           ▼         ▼
              │   ┌──────────┐ ┌────────┐ ┌────────┐
              │   │  Bronze  │ │ Silver │ │  Gold  │
              │   │  Bucket  │ │ Bucket │ │ Bucket │
              │   └──────────┘ └────────┘ └────────┘
              │
        Two-Database Architecture
        (Bring Your Own Catalog)
```

---

## Competitive Position

### vs. AWS Glue
Neutron gives you all the metadata management of Glue with zero vendor lock-in. Your data stays on your infrastructure. Multi-bucket routing and self-healing are capabilities Glue doesn't offer.

### vs. Hive Metastore
Hive Metastore is legacy infrastructure designed for Hadoop. Neutron is a modern REST catalog with health monitoring, tier routing, and a React UI — not a Thrift server from 2009.

### vs. Nessie
Nessie offers git-like branching for catalog versioning (a feature Neutron has on its roadmap). But Nessie is only a catalog — not an integrated datalake. Neutron includes self-healing, tier routing, and a full AI datalake around it.

### vs. Apache Polaris (incubating)
Polaris is Snowflake's open-source catalog donation. Neutron offers self-healing and tier routing that Polaris lacks, plus a complete AI datalake — not just a catalog server.

### vs. Unity Catalog
Databricks' Unity Catalog is tightly coupled to the Databricks ecosystem. Neutron is vendor-neutral, self-hosted, and works with any Iceberg client.

---

## Cost of Ownership (3-Year, Mid-Size Org)

| | Catalyst Neutron | AWS Glue | Hive + EMR | Polaris |
|---|---|---|---|---|
| **License** | $0 | ~$50K/yr | $0 | $0 |
| **Infrastructure** | $7K | $36K | $60K | $12K |
| **Personnel** | $50K | $75K | $100K | $75K |
| **Total** | **$57K** | **$261K** | **$460K** | **$262K** |

---

## Get Started

```bash
git clone https://github.com/SplittingAtom/catalyst.git
cd catalyst
docker compose up -d
```

Your Neutron catalog is live at `http://localhost:8000/v1/catalyst/`.

---

*Catalyst Neutron is part of the Catalyst AI Datalake by Splitting Atom.*
*A neutron triggers the chain reaction. Neutron triggers your lakehouse.*
