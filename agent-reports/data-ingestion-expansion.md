# Data Ingestion Expansion Report

**Date**: 2026-01-25
**Author**: Claude (AI Analysis)
**Status**: Proposal

## Executive Summary

Catalyst currently supports file-based ingestion (CSV, JSON, Parquet) and REST API ingestion. This report identifies additional ingestion methods that would significantly expand the platform's data integration capabilities and make it more competitive with enterprise data platforms.

## Current Capabilities

| Method | Status | Notes |
|--------|--------|-------|
| File Upload (CSV, JSON, Parquet) | Implemented | Single and bulk modes |
| Bulk Merge | Implemented | Multiple files into one table |
| REST API Ingestion | Implemented | With JSON path extraction |

## Proposed Ingestion Methods

### 1. Database Connectors (High Priority)

**Why**: Most enterprise data lives in relational databases. Direct database connectivity is essential for ETL/ELT workflows.

#### 1.1 JDBC/ODBC Connector
```
Sources: PostgreSQL, MySQL, SQL Server, Oracle, Snowflake, BigQuery
```

**Features to implement**:
- Connection string configuration with credential vault
- Full table extraction with WHERE clause filtering
- Incremental extraction based on timestamp/ID columns
- Query-based extraction (custom SQL)
- Schema discovery and preview
- Parallel extraction for large tables

**Implementation approach**:
```python
# API endpoint
POST /ingest/{namespace}/{table_name}/database
{
  "connection_type": "postgresql",
  "host": "db.example.com",
  "port": 5432,
  "database": "analytics",
  "credentials_id": "cred_abc123",  # Reference to stored credentials
  "source_table": "public.customers",
  "mode": "incremental",
  "incremental_column": "updated_at",
  "last_value": "2026-01-20T00:00:00Z"
}
```

**Libraries**: SQLAlchemy, connectorx (fast parallel reads), pyodbc

#### 1.2 MongoDB Connector
```
Sources: MongoDB, DocumentDB
```

**Features**:
- Collection extraction with query filters
- Nested document flattening options
- Schema inference from sample documents
- Change stream support for real-time sync

---

### 2. Cloud Storage Connectors (High Priority)

**Why**: Data often lands in cloud storage before processing. Native cloud connectivity eliminates manual file transfers.

#### 2.1 S3 Import (External Buckets)
```
Currently: Only configured buckets
Proposed: Any S3-compatible bucket with credentials
```

**Features**:
- Cross-account S3 access with IAM roles or access keys
- Prefix/pattern-based file discovery (`s3://bucket/data/2026-01-*/*.parquet`)
- Recursive folder ingestion
- Delta detection (only new/modified files)

**Implementation**:
```python
POST /ingest/{namespace}/{table_name}/s3
{
  "bucket": "external-data-bucket",
  "prefix": "exports/daily/",
  "pattern": "*.parquet",
  "credentials_id": "aws_external_prod",
  "recursive": true,
  "mode": "append"
}
```

#### 2.2 Google Cloud Storage (GCS)
```python
POST /ingest/{namespace}/{table_name}/gcs
{
  "bucket": "gs://analytics-exports",
  "prefix": "data/",
  "service_account_id": "gcp_sa_123"
}
```

#### 2.3 Azure Blob Storage
```python
POST /ingest/{namespace}/{table_name}/azure
{
  "container": "data-lake",
  "path": "raw/events/",
  "connection_string_id": "azure_prod"
}
```

---

### 3. Streaming Ingestion (Medium Priority)

**Why**: Real-time data processing is increasingly important. Streaming ingestion enables near-real-time analytics.

#### 3.1 Kafka Consumer
```
Sources: Apache Kafka, Confluent, Amazon MSK, Redpanda
```

**Features**:
- Topic subscription with consumer group management
- Schema Registry integration (Avro, Protobuf, JSON Schema)
- Micro-batch writes to Iceberg (configurable interval)
- Offset management and exactly-once semantics
- Dead letter queue for failed records

**Implementation**:
```python
POST /ingest/stream/kafka
{
  "bootstrap_servers": "kafka.example.com:9092",
  "topic": "user-events",
  "consumer_group": "catalyst-ingestion",
  "target_table": "analytics.bronze.user_events",
  "schema_registry_url": "http://schema-registry:8081",
  "batch_interval_seconds": 60,
  "batch_size": 10000
}
```

**Libraries**: confluent-kafka-python, aiokafka

#### 3.2 Webhook Receiver
```
Use case: Receive push notifications from external services
```

**Features**:
- Unique webhook URLs per ingestion target
- HMAC signature verification
- Request queuing for burst handling
- Transformation templates (JSONPath, JMESPath)

**Implementation**:
```python
# Create webhook endpoint
POST /ingest/webhooks
{
  "name": "stripe-events",
  "target_table": "payments.bronze.stripe_events",
  "secret": "whsec_xxx",
  "transform": {
    "event_type": "$.type",
    "event_id": "$.id",
    "data": "$.data.object"
  }
}

# Returns: https://catalyst.example.com/webhooks/wh_abc123
```

#### 3.3 Server-Sent Events (SSE) Consumer
```
Use case: Consume real-time feeds from APIs that use SSE
```

---

### 4. SaaS Connectors (Medium Priority)

**Why**: Business data lives in SaaS applications. Pre-built connectors reduce integration effort significantly.

#### 4.1 Priority Connectors

| Connector | Data Types | Complexity |
|-----------|------------|------------|
| **Salesforce** | Accounts, Contacts, Opportunities, Custom Objects | Medium |
| **HubSpot** | Contacts, Companies, Deals, Tickets | Low |
| **Stripe** | Customers, Charges, Subscriptions, Invoices | Low |
| **Google Analytics** | Sessions, Events, Conversions | Medium |
| **Shopify** | Orders, Products, Customers | Low |
| **Zendesk** | Tickets, Users, Organizations | Low |

**Implementation approach**:
- OAuth2 flow for authentication
- Incremental sync based on modified timestamps
- Full sync option for initial loads
- Rate limit handling with exponential backoff
- Cursor-based pagination

```python
POST /ingest/{namespace}/{table_name}/connector
{
  "connector": "salesforce",
  "connection_id": "sf_prod_123",
  "object": "Opportunity",
  "mode": "incremental",
  "fields": ["Id", "Name", "Amount", "CloseDate", "StageName"]
}
```

#### 4.2 Generic OAuth2 Connector
For APIs not covered by specific connectors:
```python
POST /ingest/{namespace}/{table_name}/oauth2
{
  "token_url": "https://api.example.com/oauth/token",
  "client_id": "xxx",
  "client_secret_id": "secret_123",
  "api_url": "https://api.example.com/v1/data",
  "pagination": {
    "type": "cursor",
    "cursor_param": "after",
    "cursor_path": "$.meta.next_cursor"
  }
}
```

---

### 5. Change Data Capture (CDC) (Medium Priority)

**Why**: CDC enables real-time data replication from operational databases without impacting source performance.

#### 5.1 Debezium Integration
```
Sources: PostgreSQL, MySQL, SQL Server, MongoDB (via Debezium)
```

**Features**:
- Log-based CDC (minimal source impact)
- Schema evolution handling
- Soft deletes vs hard deletes
- Snapshot + streaming mode
- Transaction ordering preservation

**Architecture**:
```
Source DB → Debezium → Kafka → Catalyst CDC Consumer → Iceberg
```

**Implementation**:
```python
POST /ingest/cdc
{
  "source": "debezium-kafka",
  "topic": "dbserver1.inventory.customers",
  "target_table": "inventory.bronze.customers_cdc",
  "merge_key": ["id"],
  "operation_column": "__op",  # I/U/D
  "timestamp_column": "__ts_ms"
}
```

---

### 6. Scheduled/Recurring Ingestion (High Priority)

**Why**: Most data pipelines run on schedules. Native scheduling eliminates external orchestration dependencies.

**Note**: Catalyst already has a Scheduler module. This extends it for ingestion.

#### 6.1 Scheduled Ingestion Jobs
```python
POST /ingest/scheduled
{
  "name": "daily-salesforce-sync",
  "schedule": "0 2 * * *",  # Cron: 2 AM daily
  "ingestion_config": {
    "type": "connector",
    "connector": "salesforce",
    "connection_id": "sf_prod",
    "object": "Opportunity",
    "target_table": "sales.bronze.opportunities",
    "mode": "incremental"
  },
  "notifications": {
    "on_failure": ["slack://channel", "email://team@example.com"]
  }
}
```

#### 6.2 File Watcher (Polling)
```python
POST /ingest/scheduled
{
  "name": "watch-s3-exports",
  "schedule": "*/15 * * * *",  # Every 15 minutes
  "ingestion_config": {
    "type": "s3",
    "bucket": "partner-data",
    "prefix": "exports/",
    "pattern": "*.csv",
    "track_processed": true,  # Only process new files
    "target_table": "partners.bronze.exports"
  }
}
```

---

### 7. Data Federation / Virtual Tables (Low Priority)

**Why**: Sometimes you want to query external data without physically ingesting it.

#### 7.1 External Table Registration
```python
POST /catalog/external-tables
{
  "name": "analytics.external.s3_logs",
  "type": "parquet",
  "location": "s3://logs-bucket/access-logs/",
  "partition_columns": ["year", "month", "day"],
  "schema": {...}
}
```

**Features**:
- Query external Parquet/ORC files via DuckDB
- Automatic partition discovery
- Push-down predicates for efficiency
- Optional materialization to Iceberg

---

### 8. Spreadsheet Import (Low Priority)

**Why**: Business users often have data in spreadsheets.

#### 8.1 Excel Import
```
Formats: .xlsx, .xls
```

**Features**:
- Sheet selection
- Range specification (A1:Z1000)
- Header row detection
- Data type inference
- Named range support

```python
POST /ingest/{namespace}/{table_name}/excel
Content-Type: multipart/form-data

file: report.xlsx
sheet: "Sales Data"
header_row: 1
data_range: "A2:F1000"
```

**Library**: openpyxl, xlrd

#### 8.2 Google Sheets Import
```python
POST /ingest/{namespace}/{table_name}/gsheets
{
  "spreadsheet_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms",
  "sheet": "Sheet1",
  "credentials_id": "google_sa_123"
}
```

---

## Implementation Roadmap

### Phase 1: Foundation (Q1 2026)
| Feature | Effort | Impact |
|---------|--------|--------|
| Scheduled Ingestion | 2 weeks | High |
| External S3 Import | 1 week | High |
| PostgreSQL Connector | 2 weeks | High |
| Credential Vault | 1 week | Required |

### Phase 2: Cloud & Databases (Q2 2026)
| Feature | Effort | Impact |
|---------|--------|--------|
| MySQL Connector | 1 week | Medium |
| GCS Import | 1 week | Medium |
| Azure Blob Import | 1 week | Medium |
| MongoDB Connector | 2 weeks | Medium |

### Phase 3: SaaS & Streaming (Q3 2026)
| Feature | Effort | Impact |
|---------|--------|--------|
| Salesforce Connector | 3 weeks | High |
| HubSpot Connector | 2 weeks | Medium |
| Kafka Consumer | 3 weeks | High |
| Webhook Receiver | 2 weeks | Medium |

### Phase 4: Advanced (Q4 2026)
| Feature | Effort | Impact |
|---------|--------|--------|
| CDC via Debezium | 4 weeks | High |
| Google Analytics | 2 weeks | Medium |
| Excel Import | 1 week | Low |
| Data Federation | 3 weeks | Low |

---

## Credential Management

All new connectors require secure credential storage. Recommend implementing:

### Credential Vault
```python
# Store credentials
POST /credentials
{
  "name": "salesforce_prod",
  "type": "oauth2",
  "client_id": "xxx",
  "client_secret": "encrypted:xxx",
  "refresh_token": "encrypted:xxx"
}

# Reference in ingestion configs
{
  "credentials_id": "salesforce_prod"
}
```

**Security requirements**:
- Encryption at rest (AES-256)
- Access control per credential
- Audit logging for credential usage
- Token refresh automation
- Secret rotation support

---

## UI Considerations

### Ingestion Tab Expansion
```
Current:
  [Single File] [Bulk Upload]

Proposed:
  [Files] [Database] [Cloud Storage] [APIs] [Connectors] [Streaming]
```

### Connection Management Page
New page under Configurations:
- List all connections with status
- Test connection button
- Credential management
- Usage statistics

### Ingestion Job Monitor
Enhance existing Scheduler tab:
- Ingestion-specific job types
- Data volume metrics
- Row count tracking
- Error drill-down

---

## Conclusion

Expanding Catalyst's ingestion capabilities will transform it from a file-based data platform to a comprehensive data integration hub. The recommended priority order is:

1. **Scheduled Ingestion** - Enables automation
2. **Database Connectors** - Unlocks enterprise data
3. **Cloud Storage Connectors** - Simplifies data lake integration
4. **SaaS Connectors** - Connects business applications
5. **Streaming Ingestion** - Enables real-time analytics

Starting with Phase 1 features (scheduled ingestion, external S3, PostgreSQL) would deliver immediate value while establishing patterns for subsequent phases.
