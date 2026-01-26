# Datalake Storage Configuration

## Catalyst Data Platform - Technical Reference

**Version:** 1.2
**Last Updated:** 2026-01-26
**Status:** Production Ready

---

## 1. Overview

### 1.1 Purpose

The Datalake Storage system provides multi-bucket S3 storage management for the Catalyst Data Platform. It enables organizations to:

- **Route data by quality tier** (sandbox, bronze, silver, gold) to different storage backends
- **Configure namespace-specific overrides** for custom data placement
- **Manage multiple S3-compatible buckets** with independent credentials
- **Track all configuration changes** with full audit history
- **Test connectivity** before deploying storage configurations

### 1.2 Key Features

| Feature | Description |
|---------|-------------|
| **Tier-Based Routing** | Automatically route data to buckets based on quality tier |
| **Namespace Overrides** | Route specific namespaces to designated buckets |
| **Multiple Credentials** | Each bucket can have its own access credentials |
| **Priority-Based Resolution** | Control bucket selection order with priority values |
| **Audit Trail** | Complete history of all bucket configuration changes |
| **Connectivity Testing** | Verify S3 access before using a bucket |
| **S3 File Browser** | Browse bucket contents with folder navigation and pagination |

### 1.3 Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Data Request                                    │
│              write("sales.gold.customers", data)                            │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Bucket Resolution Engine                             │
│                                                                              │
│   ┌─────────────────────────────────────────────────────────────────────┐  │
│   │  Resolution Order:                                                   │  │
│   │  1. Check namespace overrides (e.g., "sales.*" → bucket-a)          │  │
│   │  2. Match by tier (gold → high-performance-bucket)                  │  │
│   │  3. Fall back to default bucket                                      │  │
│   └─────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────┬──────────────────────────────────────────┘
                                   │
    ┌──────────────┬───────────────┼───────────────┬──────────────┐
    ▼              ▼               ▼               ▼              │
┌──────────┐ ┌──────────┐ ┌──────────────┐ ┌──────────────┐       │
│ Sandbox  │ │  Bronze  │ │    Silver    │ │     Gold     │       │
│  Bucket  │ │  Bucket  │ │    Bucket    │ │    Bucket    │       │
│(Dev/Test)│ │(Raw Data)│ │ (Processed)  │ │ (Analytics)  │       │
│          │ │          │ │              │ │              │       │
│ Local    │ │ MinIO/S3 │ │   MinIO/S3   │ │   AWS S3     │       │
│ Dev Env  │ │ Low-cost │ │   Standard   │ │  High IOPS   │       │
└──────────┘ └──────────┘ └──────────────┘ └──────────────┘       │
```

---

## 2. Concepts

### 2.1 Storage Tiers

Data quality tiers determine which bucket stores the data:

| Tier | Description | Typical Use Case |
|------|-------------|------------------|
| **Sandbox** | Experimental, temporary data | Development, testing, prototypes |
| **Bronze** | Raw, unprocessed data | Landing zone for ingestion |
| **Silver** | Cleaned, validated data | Intermediate processing |
| **Gold** | Aggregated, business-ready | Analytics and reporting |

Each bucket can serve one or more tiers. Configure high-performance storage for gold tier and cost-effective storage for bronze.

### 2.2 Bucket Priority

When multiple buckets serve the same tier, priority determines selection:

- **Lower numbers = higher priority** (priority 1 is checked before priority 100)
- Default priority is 100
- Valid range: 1-1000

```
Example: Two buckets serve "gold" tier
  - premium-bucket (priority: 10)  ← Selected
  - standard-bucket (priority: 100)
```

### 2.3 Namespace Overrides

Override tier-based routing for specific namespaces using glob patterns:

| Pattern | Matches |
|---------|---------|
| `sales.*` | `sales.bronze`, `sales.gold.customers` |
| `analytics.gold.*` | `analytics.gold.reports`, `analytics.gold.metrics` |
| `hr.bronze.employees` | Exact match only |

Overrides have their own priority (1-100) and are checked before tier-based routing.

### 2.4 Default Bucket

One bucket can be marked as the default fallback. It's used when:
- No bucket matches the requested tier
- No namespace override applies
- A catch-all is needed

### 2.5 Bucket Status

Each bucket has an operational status that controls its behavior:

| Status | Description |
|--------|-------------|
| **Active** | Bucket is operational and can be used for reading and writing data |
| **Readonly** | Bucket is accessible for read operations only; write operations are blocked |
| **Disabled** | Bucket is soft-deleted and excluded from all operations |
| **Archive** | Bucket is designated for storing backups of datasets; used for long-term retention and disaster recovery |

**Archive Status Use Cases:**
- Store periodic snapshots of production data
- Maintain historical versions of datasets for compliance
- Keep backups in separate storage locations for disaster recovery
- Preserve data that is no longer actively queried but must be retained

---

## 3. Database Schema

### 3.1 Entity Relationship

```
┌─────────────────────────┐
│    storage_buckets      │
├─────────────────────────┤
│ PK id (UUID)            │
│    name                 │
│    bucket_name          │
│    endpoint             │
│    region               │
│    tiers[]              │──────────────────┐
│    priority             │                  │
│    status               │                  │
│    is_default           │                  │
│    warehouse_prefix     │                  │
│    access_key_id_enc    │                  │
│    secret_access_key_enc│                  │
│    created_at           │                  │
│    updated_at           │                  │
└─────────────────────────┘                  │
         │                                   │
         │ FK                                │
         ▼                                   │
┌─────────────────────────┐                  │
│ storage_bucket_history  │                  │
├─────────────────────────┤                  │
│ PK id                   │                  │
│    bucket_id            │──────────────────┤
│    version              │                  │
│    change_type          │                  │
│    changed_by           │                  │
│    changed_at           │                  │
│    change_reason        │                  │
│    previous_config      │                  │
│    new_config           │                  │
└─────────────────────────┘                  │
                                             │
┌─────────────────────────┐                  │
│ namespace_bucket_overrides │               │
├─────────────────────────┤                  │
│ PK id                   │                  │
│    namespace_pattern    │                  │
│    bucket_id            │──────────────────┘
│    priority             │
│    description          │
│    created_at           │
└─────────────────────────┘
```

### 3.2 Table Definitions

#### `storage_buckets` - Bucket Configurations

| Column | Type | Description |
|--------|------|-------------|
| `id` | UUID | Primary key |
| `name` | VARCHAR(100) | Human-friendly display name |
| `bucket_name` | VARCHAR(255) | Actual S3 bucket name |
| `endpoint` | TEXT | S3 endpoint URL |
| `region` | VARCHAR(50) | AWS region (default: us-east-1) |
| `tiers` | TEXT[] | Array of tiers: sandbox, bronze, silver, gold |
| `priority` | INTEGER | Routing priority (1-1000) |
| `status` | VARCHAR(20) | active, readonly, disabled, archive |
| `is_default` | BOOLEAN | Whether this is the fallback bucket |
| `warehouse_prefix` | VARCHAR(255) | Path prefix within bucket |
| `has_custom_credentials` | BOOLEAN | Uses bucket-specific credentials |
| `access_key_id_enc` | TEXT | Encrypted access key (optional) |
| `secret_access_key_enc` | TEXT | Encrypted secret key (optional) |

#### `storage_bucket_history` - Audit Trail

| Column | Type | Description |
|--------|------|-------------|
| `id` | SERIAL | Primary key |
| `bucket_id` | UUID | Reference to bucket |
| `version` | INTEGER | Version number |
| `change_type` | VARCHAR(20) | create, update, delete |
| `changed_by` | VARCHAR(255) | Actor who made change |
| `changed_at` | TIMESTAMPTZ | Timestamp of change |
| `change_reason` | TEXT | Optional reason |
| `previous_config` | JSONB | Configuration before change |
| `new_config` | JSONB | Configuration after change |

#### `namespace_bucket_overrides` - Routing Overrides

| Column | Type | Description |
|--------|------|-------------|
| `id` | SERIAL | Primary key |
| `namespace_pattern` | VARCHAR(255) | Glob pattern (e.g., "sales.*") |
| `bucket_id` | UUID | Target bucket |
| `priority` | INTEGER | Override priority (1-100) |
| `description` | TEXT | Optional description |

---

## 4. API Reference

### Base URL: `/storage`

### 4.1 Status Endpoint

#### Get Storage Status

```http
GET /storage/status
```

**Response:**
```json
{
  "multi_bucket_enabled": true,
  "bucket_count": 3,
  "default_bucket": "data-lake-primary",
  "tier_coverage": {
    "sandbox": true,
    "bronze": true,
    "silver": true,
    "gold": true
  }
}
```

### 4.2 Bucket CRUD Endpoints

#### List Buckets

```http
GET /storage/buckets?include_disabled=false
```

**Response:**
```json
{
  "buckets": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "name": "Production Data Lake",
      "bucket_name": "catalyst-prod-data",
      "endpoint": "http://minio:9000",
      "region": "us-east-1",
      "tiers": ["bronze", "silver", "gold"],
      "priority": 100,
      "status": "active",
      "is_default": true,
      "warehouse_prefix": "warehouse",
      "has_custom_credentials": false,
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-20T14:30:00Z"
    }
  ],
  "total": 1
}
```

#### Create Bucket

```http
POST /storage/buckets
Content-Type: application/json

{
  "name": "Analytics Storage",
  "bucket_name": "catalyst-analytics",
  "endpoint": "https://s3.us-west-2.amazonaws.com",
  "region": "us-west-2",
  "tiers": ["gold"],
  "priority": 50,
  "warehouse_prefix": "iceberg",
  "is_default": false,
  "description": "High-performance storage for gold tier analytics",
  "access_key_id": "AKIAIOSFODNN7EXAMPLE",
  "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
}
```

#### Update Bucket

```http
PUT /storage/buckets/{bucket_id}
Content-Type: application/json

{
  "name": "Analytics Storage (Updated)",
  "tiers": ["silver", "gold"],
  "priority": 25,
  "status": "active",
  "change_reason": "Added silver tier support"
}
```

#### Delete Bucket

```http
DELETE /storage/buckets/{bucket_id}
```

**Note:** Deleting a bucket marks it as disabled rather than removing it. This preserves audit history.

### 4.3 Connectivity Testing

#### Test Bucket Connection (Existing Bucket)

```http
POST /storage/buckets/{bucket_id}/test
```

**Response:**
```json
{
  "success": true,
  "message": "Successfully connected to bucket",
  "latency_ms": 45.2,
  "bucket_exists": true,
  "can_read": true,
  "can_write": true
}
```

#### Test Connection (Before Creating Bucket)

Test S3 connectivity without creating a bucket first. Useful for validating connection settings in the "Add Storage Bucket" dialog.

```http
POST /storage/test-connection
Content-Type: application/json

{
  "bucket_name": "my-bucket",
  "endpoint": "http://minio:9000",
  "region": "us-east-1",
  "warehouse_prefix": "warehouse",
  "access_key_id": "optional-key",
  "secret_access_key": "optional-secret"
}
```

**Response (Success):**
```json
{
  "success": true,
  "message": "Connection successful! Bucket exists with full read/write access.",
  "latency_ms": 45.2,
  "bucket_exists": true,
  "can_read": true,
  "can_write": true
}
```

**Response (Failure - Bucket Not Found):**
```json
{
  "success": false,
  "message": "Bucket 'my-bucket' does not exist",
  "latency_ms": 32.1,
  "bucket_exists": false,
  "can_read": false,
  "can_write": false
}
```

**Response (Failure - Access Denied):**
```json
{
  "success": false,
  "message": "Access denied to bucket 'my-bucket'. Check credentials and bucket permissions.",
  "latency_ms": 28.5,
  "bucket_exists": null,
  "can_read": false,
  "can_write": false
}
```

**Response (Failure - Invalid Credentials):**
```json
{
  "success": false,
  "message": "Invalid access key ID. Check your credentials.",
  "latency_ms": 15.3,
  "bucket_exists": null,
  "can_read": false,
  "can_write": false
}
```

**Response (Failure - Connection Error):**
```json
{
  "success": false,
  "message": "Cannot connect to endpoint 'http://minio:9000'. Check the URL and network connectivity.",
  "bucket_exists": null,
  "can_read": false,
  "can_write": false
}
```

**Notes:**
- If `access_key_id` and `secret_access_key` are omitted, the API uses default credentials from environment variables (`S3_ACCESS_KEY`, `S3_SECRET_KEY`)
- The test creates a temporary file in the bucket to verify write access, then immediately deletes it
- Credentials are never logged or exposed in error messages

### 4.4 Browse Bucket Contents

Browse files and folders within an S3 bucket. Navigate the folder hierarchy within a bucket's warehouse prefix.

#### Browse Bucket

```http
GET /storage/buckets/{bucket_id}/browse?prefix=&max_keys=100
```

**Parameters:**

| Name | Type | Default | Description |
|------|------|---------|-------------|
| prefix | string | "" | Folder path to list (relative to warehouse_prefix) |
| delimiter | string | "/" | Hierarchy delimiter |
| max_keys | int | 100 | Items per page (1-1000) |
| continuation_token | string | null | Pagination token from previous response |

**Response:**
```json
{
  "bucket_id": "550e8400-e29b-41d4-a716-446655440000",
  "bucket_name": "catalyst-prod-data",
  "display_name": "Production Data Lake",
  "prefix": "bronze/customers/",
  "metrics": {
    "total_bytes": 1073741824,
    "total_objects": 1234,
    "size": {
      "value": 1.0,
      "unit": "GB",
      "formatted": "1.00 GB"
    },
    "tiers": ["bronze", "silver"],
    "status": "active"
  },
  "folders": [
    {
      "name": "2024",
      "prefix": "bronze/customers/2024/"
    },
    {
      "name": "2023",
      "prefix": "bronze/customers/2023/"
    }
  ],
  "objects": [
    {
      "key": "bronze/customers/data-001.parquet",
      "name": "data-001.parquet",
      "size": 47395635,
      "size_formatted": {
        "value": 45.2,
        "unit": "MB",
        "formatted": "45.20 MB"
      },
      "last_modified": "2026-01-15T10:30:00Z",
      "etag": "\"d41d8cd98f00b204e9800998ecf8427e\"",
      "storage_class": "STANDARD"
    }
  ],
  "is_truncated": true,
  "next_continuation_token": "abc123...",
  "key_count": 100
}
```

**Path Handling:**
- Paths are relative to the bucket's `warehouse_prefix`
- Use empty prefix (`""`) to list the root
- Use the `prefix` from a folder object to navigate into it

**Pagination:**
- Default page size is 100 items (max 1000)
- If `is_truncated` is `true`, use `next_continuation_token` for the next page

**Examples:**
```bash
# List root
GET /storage/buckets/{id}/browse

# List bronze folder
GET /storage/buckets/{id}/browse?prefix=bronze/

# Navigate deeper
GET /storage/buckets/{id}/browse?prefix=bronze/customers/2024/

# Load more items
GET /storage/buckets/{id}/browse?prefix=bronze/&continuation_token=abc123...
```

**Errors:**
- `403` - Access denied to bucket (check credentials/policy)
- `404` - Bucket not found or does not exist

---

### 4.5 Bucket History

#### Get Change History

```http
GET /storage/buckets/{bucket_id}/history?limit=50
```

**Response:**
```json
[
  {
    "id": 1,
    "bucket_id": "550e8400-e29b-41d4-a716-446655440000",
    "version": 3,
    "change_type": "update",
    "changed_by": "admin@example.com",
    "changed_at": "2026-01-20T14:30:00Z",
    "change_reason": "Added silver tier support",
    "previous_config": {
      "tiers": ["gold"],
      "priority": 50
    },
    "new_config": {
      "tiers": ["silver", "gold"],
      "priority": 25
    }
  }
]
```

### 4.5 Bucket Resolution

#### Resolve Bucket for Namespace/Tier

```http
GET /storage/resolve?namespace=sales.gold&tier=gold
```

**Response:**
```json
{
  "bucket_id": "550e8400-e29b-41d4-a716-446655440000",
  "bucket_name": "catalyst-analytics",
  "endpoint": "https://s3.us-west-2.amazonaws.com",
  "warehouse_prefix": "iceberg",
  "warehouse_path": "s3://catalyst-analytics/iceberg",
  "region": "us-west-2",
  "resolution_method": "tier"
}
```

Resolution methods:
- `override` - Matched by namespace override
- `tier` - Matched by tier configuration
- `default` - Used default fallback bucket

### 4.6 Namespace Overrides

#### List Overrides

```http
GET /storage/overrides
```

**Response:**
```json
{
  "overrides": [
    {
      "id": 1,
      "namespace_pattern": "sales.*",
      "bucket_id": "550e8400-e29b-41d4-a716-446655440000",
      "bucket_name": "catalyst-sales",
      "priority": 10,
      "description": "Route all sales data to dedicated bucket",
      "created_at": "2026-01-18T09:00:00Z"
    }
  ],
  "total": 1
}
```

#### Create Override

```http
POST /storage/overrides
Content-Type: application/json

{
  "namespace_pattern": "analytics.gold.*",
  "bucket_id": "550e8400-e29b-41d4-a716-446655440000",
  "priority": 20,
  "description": "Premium storage for analytics gold tier"
}
```

#### Delete Override

```http
DELETE /storage/overrides/{override_id}
```

---

## 5. UI Configuration

### 5.1 Accessing Storage Settings

1. Navigate to **System Configurations** (`/configurations`)
2. Select the **Storage** tab
3. Use sub-tabs to switch between **Buckets** and **Namespace Overrides**

### 5.2 Creating a Bucket

1. Click **Add Bucket**
2. Fill in required fields:
   - **Display Name**: Human-friendly name (e.g., "Production Data Lake")
   - **S3 Bucket Name**: Actual bucket name (e.g., "catalyst-prod-data")
   - **S3 Endpoint**: URL of your S3-compatible storage
3. Select quality tiers this bucket should serve
4. Set priority (lower = higher priority)
5. Optionally add custom credentials
6. **Test Connection** (recommended): Click the "Test Connection" button to verify:
   - The endpoint is reachable
   - The bucket exists
   - Credentials have read/write access
7. Click **Create Bucket**

**Test Connection Results:**
- ✓ **Bucket exists** - The S3 bucket was found
- ✓ **Read access** - Can list objects in the bucket
- ✓ **Write access** - Can create and delete test objects
- Shows latency in milliseconds for performance verification

### 5.3 Testing Connectivity

**Before Creating (in the Add Bucket dialog):**
1. Fill in the S3 bucket details
2. Click **Test Connection**
3. Review results and fix any issues before creating

**After Creating (from the bucket list):**
1. Find the bucket in the list
2. Click the **⋮** menu
3. Select **Test Connection**
4. View results showing read/write permissions and latency

### 5.4 Viewing History

1. Click the **⋮** menu on any bucket
2. Select **View History**
3. Expand rows to see configuration diffs between versions

### 5.5 Adding Namespace Overrides

1. Switch to the **Namespace Overrides** sub-tab
2. Click **Add Override**
3. Enter the namespace pattern (e.g., `sales.*`)
4. Select the target bucket
5. Set priority (higher = checked first)
6. Click **Create Override**

### 5.6 Browsing Bucket Contents

The S3 File Browser lets you explore files and folders within any configured bucket.

**Accessing the Browser:**
1. Click the **Storage** indicator in the header bar (shows total storage size)
2. In the Storage Breakdown Dialog, find the bucket you want to browse
3. Click the **Browse** button on the bucket row

**Browser Interface:**

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Browse: Production Data Lake                                         [X]  │
│  Explore files and folders in catalyst-prod-data                           │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │ Total Size: 1.23 GB  |  Objects: 1,234  |  Tiers: bronze, silver     │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│  [<] [^] [Home] [Refresh]  │  catalyst-prod-data > bronze > customers >    │
├─────────────────────────────────────────────────────────────────────────────┤
│  Name                              │  Size      │  Modified      │  Type   │
│ ─────────────────────────────────────────────────────────────────────────── │
│  [Folder] 2024/                    │     —      │      —         │ Folder  │
│  [Folder] 2023/                    │     —      │      —         │ Folder  │
│  [Parquet] data-001.parquet        │  45.2 MB   │ Jan 15, 2026   │ Parquet │
│  [Parquet] data-002.parquet        │  42.8 MB   │ Jan 14, 2026   │ Parquet │
├─────────────────────────────────────────────────────────────────────────────┤
│  4 folders, 12 files (more available)                    [Load More]       │
└─────────────────────────────────────────────────────────────────────────────┘
```

**Navigation Controls:**
| Button | Action |
|--------|--------|
| **Back** (`<`) | Return to previous location |
| **Up** (`^`) | Go up one folder level |
| **Home** | Return to bucket root |
| **Refresh** | Reload current folder |

**Breadcrumb Navigation:**
- Click any folder segment in the breadcrumb to jump directly to it
- The current folder is displayed (not clickable)

**File List Features:**
- Folders are listed first, then files
- Click a folder row to navigate into it
- Files show size (formatted), modification date, and type
- File types: Parquet, CSV, JSON, Avro, ORC, and generic files

**Pagination:**
- Default page size is 100 items
- If more items exist, "(more available)" is shown
- Click **Load More** to fetch additional items

**Error Handling:**

The browser displays contextual error messages:

| Error | Icon | Description |
|-------|------|-------------|
| Access Denied | Shield | Check S3 credentials and bucket policy |
| Not Found | Server | Bucket may have been deleted or renamed |
| Invalid Credentials | Key | Update credentials in bucket configuration |
| Connection Error | Server | Check network connectivity to endpoint |

---

## 6. Configuration Examples

### 6.1 Tiered Storage Setup

**Scenario:** Separate storage by data quality with different performance characteristics.

```json
// Sandbox bucket - Development and testing
{
  "name": "Sandbox Storage",
  "bucket_name": "datalake-sandbox",
  "endpoint": "http://minio-dev:9000",
  "tiers": ["sandbox"],
  "priority": 100,
  "description": "Experimental data and prototypes"
}

// Bronze bucket - High capacity, low cost
{
  "name": "Bronze Storage",
  "bucket_name": "datalake-bronze",
  "endpoint": "http://minio-standard:9000",
  "tiers": ["bronze"],
  "priority": 100,
  "is_default": true
}

// Silver bucket - Balanced performance
{
  "name": "Silver Storage",
  "bucket_name": "datalake-silver",
  "endpoint": "http://minio-standard:9000",
  "tiers": ["silver"],
  "priority": 100
}

// Gold bucket - High performance
{
  "name": "Gold Storage",
  "bucket_name": "datalake-gold",
  "endpoint": "https://s3.amazonaws.com",
  "tiers": ["gold"],
  "priority": 100
}
```

### 6.2 Multi-Region Setup

**Scenario:** Route data to region-specific buckets based on namespace.

```json
// US bucket
{
  "name": "US Data Lake",
  "bucket_name": "datalake-us",
  "endpoint": "https://s3.us-east-1.amazonaws.com",
  "region": "us-east-1",
  "tiers": ["sandbox", "bronze", "silver", "gold"]
}

// EU bucket
{
  "name": "EU Data Lake",
  "bucket_name": "datalake-eu",
  "endpoint": "https://s3.eu-west-1.amazonaws.com",
  "region": "eu-west-1",
  "tiers": ["sandbox", "bronze", "silver", "gold"]
}

// Override for EU data
{
  "namespace_pattern": "eu.*",
  "bucket_id": "<eu-bucket-id>",
  "priority": 10,
  "description": "Route EU namespaces to EU bucket"
}
```

### 6.3 Department Isolation

**Scenario:** Each department gets its own storage bucket.

```json
// Sales bucket
{
  "name": "Sales Department",
  "bucket_name": "sales-data",
  "tiers": ["sandbox", "bronze", "silver", "gold"]
}

// Override
{
  "namespace_pattern": "sales.*",
  "bucket_id": "<sales-bucket-id>",
  "priority": 10
}

// HR bucket
{
  "name": "HR Department",
  "bucket_name": "hr-data",
  "tiers": ["sandbox", "bronze", "silver", "gold"]
}

// Override
{
  "namespace_pattern": "hr.*",
  "bucket_id": "<hr-bucket-id>",
  "priority": 10
}
```

---

## 7. Backend Integration

### 7.1 Using Storage Resolution in Code

```python
from core.storage_repository import StorageRepository
from config.settings import get_app_db_uri

# Initialize repository
repo = StorageRepository(get_app_db_uri())

# Resolve bucket for a namespace and tier
resolution = repo.resolve_bucket("sales.gold.customers", "gold")
if resolution:
    print(f"Using bucket: {resolution.bucket_name}")
    print(f"Warehouse path: {resolution.warehouse_path}")
    print(f"Resolution method: {resolution.resolution_method}")
```

### 7.2 Getting Bucket Credentials

```python
# Get bucket with credentials (internal use only)
bucket = repo.get_bucket_with_credentials(bucket_id)
if bucket.access_key_id:
    # Use bucket-specific credentials
    s3_client = create_s3_client(
        endpoint=bucket.endpoint,
        access_key=bucket.access_key_id,
        secret_key=bucket.secret_access_key
    )
else:
    # Use default credentials from environment
    s3_client = create_default_s3_client()
```

---

## 8. Initial Setup

### 8.1 Prerequisites

Have your S3 configuration available (endpoint, bucket name, credentials).

### 8.2 Setup Steps

```bash
# 1. Check current configuration
curl http://localhost:8000/storage/status

# 2. Create your first bucket
curl -X POST http://localhost:8000/storage/buckets \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Primary Data Lake",
    "bucket_name": "your-bucket",
    "endpoint": "http://your-minio:9000",
    "tiers": ["sandbox", "bronze", "silver", "gold"],
    "is_default": true
  }'

# 3. Verify bucket is active
curl http://localhost:8000/storage/buckets

# 4. Test connectivity
curl -X POST http://localhost:8000/storage/buckets/{bucket_id}/test
```

---

## 9. Security Considerations

### 9.1 Credential Storage

- Bucket credentials are encrypted at rest using Fernet symmetric encryption
- Credentials are never exposed in API responses (only `has_custom_credentials: true/false`)
- If no custom credentials are provided, the bucket uses default credentials from environment variables

### 9.2 Access Control

When authentication is enabled:
- Bucket management requires `configuration:admin` permission
- Read-only users cannot modify bucket configurations
- All changes are logged with actor identity

### 9.3 Best Practices

1. **Use IAM roles** where possible instead of access keys
2. **Rotate credentials** regularly via the update API
3. **Limit bucket permissions** to minimum required (read/write to warehouse prefix)
4. **Monitor audit logs** for unauthorized changes

---

## 10. Troubleshooting

### 10.1 Bucket Not Resolving

**Symptom:** Data going to wrong bucket or default bucket

```bash
# Check resolution for specific namespace/tier
curl "http://localhost:8000/storage/resolve?namespace=sales.gold&tier=gold"

# Verify bucket has correct tier configured
curl http://localhost:8000/storage/buckets | jq '.buckets[] | {name, tiers, priority}'

# Check for conflicting overrides
curl http://localhost:8000/storage/overrides
```

### 10.2 Connectivity Test Fails

**Symptom:** "Test Connection" returns failure

```bash
# Check bucket configuration
curl http://localhost:8000/storage/buckets/{bucket_id}

# Verify endpoint is reachable from API server
curl -I http://your-endpoint:9000

# Check credentials (if custom)
# Ensure access_key_id and secret_access_key were provided correctly
```

### 10.3 Missing Tier Coverage

**Symptom:** "No bucket configured for tier 'X'"

```bash
# Check tier coverage
curl http://localhost:8000/storage/status | jq '.tier_coverage'

# Add missing tier to an existing bucket
curl -X PUT http://localhost:8000/storage/buckets/{bucket_id} \
  -H "Content-Type: application/json" \
  -d '{"tiers": ["sandbox", "bronze", "silver", "gold"]}'
```

---

## 11. File Reference

### Backend Files

| File | Purpose |
|------|---------|
| `api/routes/storage.py` | REST API endpoints |
| `core/storage_repository.py` | Database operations |
| `models/storage.py` | Pydantic models |
| `docker/supabase/init/02-storage-schema.sql` | Database schema |

### Frontend Files

| File | Purpose |
|------|---------|
| `ui/src/types/storage.ts` | TypeScript interfaces |
| `ui/src/lib/api.ts` | API client functions |
| `ui/src/components/storage/storage-buckets.tsx` | Bucket management UI |
| `ui/src/components/storage/namespace-overrides.tsx` | Override management UI |
| `ui/src/components/storage/bucket-form-dialog.tsx` | Create/edit bucket form |
| `ui/src/components/storage/bucket-history-dialog.tsx` | Audit history viewer |
| `ui/src/components/storage/tier-badge.tsx` | Tier/status badges |
| `ui/src/components/storage/storage-breakdown-dialog.tsx` | Storage breakdown with browse buttons |

### S3 File Browser Files

| File | Purpose |
|------|---------|
| `ui/src/components/storage/s3-file-browser/index.tsx` | Public exports |
| `ui/src/components/storage/s3-file-browser/s3-browser-dialog.tsx` | Main dialog with error handling |
| `ui/src/components/storage/s3-file-browser/breadcrumb-nav.tsx` | Path navigation with Back/Up/Home/Refresh |
| `ui/src/components/storage/s3-file-browser/bucket-metrics-card.tsx` | Bucket metrics display |
| `ui/src/components/storage/s3-file-browser/file-list-table.tsx` | File/folder table with skeletons |
| `ui/src/components/storage/s3-file-browser/file-icon.tsx` | File type icons |
| `ui/src/components/storage/s3-file-browser/use-s3-browser.ts` | State management hook |

---

**Document Maintainer:** Catalyst Platform Team
**Review Cycle:** Quarterly
