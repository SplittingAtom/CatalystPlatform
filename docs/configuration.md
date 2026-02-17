# Configuration Management System Architecture

## Catalyst Data Platform - Technical Reference

**Version:** 2.2
**Last Updated:** 2026-01-26
**Status:** Production Ready

---

## 1. Overview

### 1.1 Purpose

The Configuration Management System provides a centralized, database-backed solution for managing application configuration across Catalyst Data Platform. It replaces the traditional environment-variable-only approach with a hybrid system that offers:

- **Database-first configuration** with environment variable fallback
- **Version control** for all configuration changes
- **Complete audit trail** of who changed what and when
- **Feature flags** for controlled feature rollouts
- **Environment support** (production, staging, development)
- **Hot-reload capability** via cache invalidation

### 1.2 Why This Matters

| Before (Phase 1) | After (Phase 2) |
|------------------|-----------------|
| Configurations in `.env` files only | Database-backed with `.env` fallback |
| No history of changes | Full version history with rollback |
| No audit trail | Complete audit logging (actor, IP, timestamp) |
| Restart required for changes | Hot-reload via cache invalidation |
| No feature flags | Built-in feature flag system |
| Single environment | Multi-environment support |

### 1.3 Design Principles

1. **Database-First**: Always try the database before falling back to environment variables
2. **Immutability**: Configuration changes create new versions, old values are preserved
3. **Auditability**: Every action is logged with actor, timestamp, and IP address
4. **Graceful Degradation**: If database is unavailable, fall back to environment variables
5. **Secret Protection**: Sensitive values are masked in API responses

### 1.4 Requirement for New Features

**All new features in Catalyst MUST use this configuration system.** Do not:
- Hardcode configuration values
- Create new `.env` variables without corresponding database config keys
- Bypass the `HybridConfigLoader` for runtime configuration

---

## 2. Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Frontend (UI)                                  │
│          Next.js 15 + React 19 + shadcn/ui + Tailwind                      │
│                                                                             │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────────┐   │
│  │ ConfigList  │  │FeatureFlags│  │ConfigHistory│  │   AuditLog      │   │
│  │ Component   │  │ Component  │  │ Component   │  │   Component     │   │
│  └──────┬──────┘  └──────┬─────┘  └──────┬──────┘  └───────┬─────────┘   │
│         │                │               │                  │             │
│         └────────────────┴───────────────┴──────────────────┘             │
│                                    │                                       │
│                         ┌──────────▼──────────┐                           │
│                         │   API Client        │                           │
│                         │ (ui/src/lib/api.ts) │                           │
│                         └──────────┬──────────┘                           │
└────────────────────────────────────┼───────────────────────────────────────┘
                                     │ HTTP/REST
                                     ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                             Backend (API)                                   │
│                    FastAPI + Python 3.11                                   │
│                                                                             │
│  ┌────────────────────────────────────────────────────────────────────┐   │
│  │                    API Routes (config_v2.py)                        │   │
│  │  /config/v2        - Configuration CRUD                             │   │
│  │  /config/v2/flags  - Feature Flags                                  │   │
│  │  /config/v2/audit  - Audit Log                                      │   │
│  │  /config/v2/status - System Status                                  │   │
│  └────────────────────────────────────┬───────────────────────────────┘   │
│                                       │                                    │
│  ┌────────────────────────────────────▼───────────────────────────────┐   │
│  │              HybridConfigLoader (config/settings.py)                │   │
│  │                                                                     │   │
│  │    ┌─────────────────────────────────────────────────────────┐    │   │
│  │    │  Resolution Order:                                       │    │   │
│  │    │  1. Check in-memory cache (TTL: 5 min)                  │    │   │
│  │    │  2. Query PostgreSQL database                            │    │   │
│  │    │  3. Fall back to environment variables                   │    │   │
│  │    │  4. Use default values                                   │    │   │
│  │    └─────────────────────────────────────────────────────────┘    │   │
│  └────────────────────────────────────┬───────────────────────────────┘   │
│                                       │                                    │
│  ┌────────────────────────────────────▼───────────────────────────────┐   │
│  │              ConfigRepository (core/config_repository.py)           │   │
│  │                                                                     │   │
│  │  - CRUD operations for configurations                              │   │
│  │  - Feature flag management                                         │   │
│  │  - Version history tracking                                        │   │
│  │  - Audit log recording                                             │   │
│  └────────────────────────────────────┬───────────────────────────────┘   │
└────────────────────────────────────────┼───────────────────────────────────┘
                                         │ psycopg2
                                         ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     Supabase PostgreSQL Database                            │
│            (Application database - port 5433, NOT Iceberg catalog)         │
│                                                                             │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────────────────┐│
│  │   app_config    │  │ config_history  │  │       feature_flags        ││
│  │                 │  │                 │  │                             ││
│  │ - config_key    │  │ - config_key    │  │ - flag_key                  ││
│  │ - config_value  │  │ - config_value  │  │ - enabled                   ││
│  │ - environment   │  │ - version       │  │ - description               ││
│  │ - version       │  │ - change_type   │  │ - metadata                  ││
│  │ - is_secret     │  │ - changed_by    │  └─────────────────────────────┘│
│  └─────────────────┘  └─────────────────┘                                 │
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────┐  │
│  │                          audit_log                                   │  │
│  │  - entity_type (config, feature_flag)                               │  │
│  │  - entity_key                                                        │  │
│  │  - action (create, read, update, delete, rollback, toggle)          │  │
│  │  - old_value, new_value                                              │  │
│  │  - actor, actor_ip, performed_at                                     │  │
│  └─────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Database Schema

### 3.1 Entity Relationship Diagram

```
┌─────────────────────┐       ┌─────────────────────┐
│     app_config      │       │   config_history    │
├─────────────────────┤       ├─────────────────────┤
│ PK id               │       │ PK id               │
│    config_key       │──────▶│    config_key       │
│    config_value     │       │    config_value     │
│    environment      │       │    version          │
│    version          │       │    environment      │
│    description      │       │    change_type      │
│    is_secret        │       │    changed_by       │
│    created_at       │       │    changed_at       │
│    updated_at       │       │    change_reason    │
└─────────────────────┘       │    previous_value   │
                              └─────────────────────┘

┌─────────────────────┐       ┌─────────────────────┐
│   feature_flags     │       │     audit_log       │
├─────────────────────┤       ├─────────────────────┤
│ PK id               │       │ PK id               │
│ UK flag_key         │       │    entity_type      │
│    enabled          │       │    entity_key       │
│    description      │       │    action           │
│    metadata         │       │    old_value        │
│    created_at       │       │    new_value        │
│    updated_at       │       │    actor            │
└─────────────────────┘       │    actor_ip         │
                              │    performed_at     │
                              │    metadata         │
                              └─────────────────────┘
```

### 3.2 Table Definitions

#### `app_config` - Current Configuration Values

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | SERIAL | PRIMARY KEY | Auto-increment ID |
| `config_key` | VARCHAR(255) | NOT NULL | Dot-notation key (e.g., `s3.endpoint`) |
| `config_value` | JSONB | NOT NULL | JSON value (string, number, object, array) |
| `environment` | VARCHAR(50) | NOT NULL, DEFAULT 'production' | Environment name |
| `version` | INTEGER | NOT NULL, DEFAULT 1 | Current version number |
| `description` | TEXT | | Human-readable description |
| `is_secret` | BOOLEAN | DEFAULT FALSE | If true, value is masked in responses |
| `created_at` | TIMESTAMPTZ | DEFAULT NOW() | Creation timestamp |
| `updated_at` | TIMESTAMPTZ | DEFAULT NOW() | Last update timestamp |

**Unique Constraint:** `(config_key, environment)`

#### `config_history` - Version History

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | SERIAL | PRIMARY KEY | Auto-increment ID |
| `config_key` | VARCHAR(255) | NOT NULL | Configuration key |
| `config_value` | JSONB | NOT NULL | Value at this version |
| `version` | INTEGER | NOT NULL | Version number |
| `environment` | VARCHAR(50) | NOT NULL | Environment name |
| `change_type` | VARCHAR(20) | CHECK IN ('create', 'update', 'delete', 'rollback') | Type of change |
| `changed_by` | VARCHAR(255) | DEFAULT 'system' | Actor who made change |
| `changed_at` | TIMESTAMPTZ | DEFAULT NOW() | Change timestamp |
| `change_reason` | TEXT | | Optional reason for change |
| `previous_value` | JSONB | | Value before this change |

#### `feature_flags` - Feature Toggles

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | SERIAL | PRIMARY KEY | Auto-increment ID |
| `flag_key` | VARCHAR(255) | UNIQUE, NOT NULL | Unique flag identifier |
| `enabled` | BOOLEAN | DEFAULT FALSE | Whether flag is enabled |
| `description` | TEXT | | Flag description |
| `metadata` | JSONB | DEFAULT '{}' | Additional metadata |
| `created_at` | TIMESTAMPTZ | DEFAULT NOW() | Creation timestamp |
| `updated_at` | TIMESTAMPTZ | DEFAULT NOW() | Last update timestamp |

#### `audit_log` - Complete Audit Trail

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | SERIAL | PRIMARY KEY | Auto-increment ID |
| `entity_type` | VARCHAR(50) | NOT NULL | Entity type (`config`, `feature_flag`) |
| `entity_key` | VARCHAR(255) | NOT NULL | Entity identifier |
| `action` | VARCHAR(20) | CHECK IN ('create', 'read', 'update', 'delete', 'rollback', 'toggle') | Action performed |
| `old_value` | JSONB | | Value before action |
| `new_value` | JSONB | | Value after action |
| `actor` | VARCHAR(255) | DEFAULT 'system' | Who performed action |
| `actor_ip` | VARCHAR(45) | | IP address of actor |
| `performed_at` | TIMESTAMPTZ | DEFAULT NOW() | Action timestamp |
| `metadata` | JSONB | | Additional context |

---

## 4. API Reference

### Base URL: `/config/v2`

### 4.1 Configuration Endpoints

#### List Configurations

```http
GET /config/v2?environment=production
```

**Response:**
```json
{
  "configs": [
    {
      "id": 1,
      "config_key": "s3.endpoint",
      "config_value": "http://192.168.1.5:9000",
      "environment": "production",
      "version": 3,
      "description": "S3-compatible storage endpoint",
      "is_secret": false,
      "created_at": "2026-01-15T10:00:00Z",
      "updated_at": "2026-01-19T14:30:00Z"
    }
  ],
  "total": 1,
  "environment": "production"
}
```

#### Get Configuration

```http
GET /config/v2/{key}?environment=production
```

#### Create Configuration

```http
POST /config/v2
Content-Type: application/json

{
  "config_key": "s3.endpoint",
  "config_value": "http://192.168.1.5:9000",
  "environment": "production",
  "description": "S3-compatible storage endpoint",
  "is_secret": false
}
```

#### Update Configuration

```http
PUT /config/v2/{key}?environment=production
Content-Type: application/json

{
  "config_value": "http://new-endpoint:9000",
  "description": "Updated endpoint",
  "change_reason": "Migrated to new storage cluster"
}
```

#### Delete Configuration

```http
DELETE /config/v2/{key}?environment=production
```

### 4.2 History & Rollback Endpoints

#### Get Configuration History

```http
GET /config/v2/{key}/history?environment=production&limit=50
```

#### Rollback to Version

```http
POST /config/v2/{key}/rollback?environment=production
Content-Type: application/json

{
  "version": 2,
  "reason": "New endpoint causing connectivity issues"
}
```

### 4.3 Feature Flag Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/config/v2/flags` | List all feature flags |
| POST | `/config/v2/flags` | Create feature flag |
| GET | `/config/v2/flags/{key}` | Get feature flag |
| PUT | `/config/v2/flags/{key}` | Update feature flag |
| POST | `/config/v2/flags/{key}/toggle` | Toggle feature flag |
| DELETE | `/config/v2/flags/{key}` | Delete feature flag |

### 4.4 Audit & Status Endpoints

#### Get Audit Log

```http
GET /config/v2/audit?entity_type=config&entity_key=s3.endpoint&limit=100&offset=0
```

#### Get System Status

```http
GET /config/v2/status
```

#### Get Configuration Sources

Shows where each configuration value was loaded from (database, environment, or default).

```http
GET /config/v2/status/sources
```

**Response:**
```json
{
  "sources": {
    "s3.endpoint": {
      "value": "http://localhost:9000",
      "source": "environment",
      "env_var": "S3_ENDPOINT",
      "cached": false
    },
    "catalog.pg_password": {
      "value": "********",
      "source": "environment",
      "env_var": "CATALOG_PG_PASSWORD",
      "cached": false
    }
  },
  "summary": {
    "total_keys": 11,
    "by_source": {"environment": 6, "default": 5},
    "db_available": true,
    "cache_entries": 3,
    "cache_ttl_seconds": 300
  }
}
```

**Source Values:**
- `database` - Value loaded from `app_config` table
- `environment` - Value loaded from `.env` file or environment variable
- `default` - No value found, using hardcoded default
- `cache` - Value served from cache (original source unknown)

#### Reload Cache

```http
POST /config/v2/reload?key=s3.endpoint
```

---

## 5. Configuration Resolution

### 5.1 Resolution Order

```
┌─────────────────────────────────────────────────────────────┐
│                    Configuration Request                     │
│                    get("s3.endpoint")                       │
└──────────────────────────┬──────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────┐
│ 1. CHECK IN-MEMORY CACHE                                    │
│    Key: "s3.endpoint:production"                            │
│    TTL: 5 minutes (300 seconds)                             │
│    Cache Hit? ──Yes──▶ Return cached value                  │
│         │ No                                                 │
└─────────┼───────────────────────────────────────────────────┘
          │
          ▼
┌─────────────────────────────────────────────────────────────┐
│ 2. QUERY DATABASE                                           │
│    SELECT config_value FROM app_config                      │
│    WHERE config_key = 's3.endpoint'                         │
│    AND environment = 'production'                           │
│    Found? ──Yes──▶ Cache & return value                     │
│         │ No                                                 │
└─────────┼───────────────────────────────────────────────────┘
          │
          ▼
┌─────────────────────────────────────────────────────────────┐
│ 3. CHECK ENVIRONMENT VARIABLE                               │
│    Key mapping: s3.endpoint → S3_ENDPOINT                   │
│    Env var exists? ──Yes──▶ Cache & return value            │
│         │ No                                                 │
└─────────┼───────────────────────────────────────────────────┘
          │
          ▼
┌─────────────────────────────────────────────────────────────┐
│ 4. RETURN DEFAULT VALUE                                     │
│    Return the default provided in get() call                │
└─────────────────────────────────────────────────────────────┘
```

### 5.2 Key Mapping

| Config Key | Environment Variable | Notes |
|------------|---------------------|-------|
| `platform.url` | `PLATFORM_URL` | Base URL for platform (default: 192.168.1.18) |
| `s3.endpoint` | `S3_ENDPOINT` | **Fallback only** - primary config in `storage_buckets` table |
| `s3.access_key` | `S3_ACCESS_KEY` | **Fallback only** - primary config in database |
| `s3.secret_key` | `S3_SECRET_KEY` | **Fallback only** - primary config in database |
| `s3.bucket` | `S3_BUCKET` | **Fallback only** - primary config in database |
| `s3.region` | `S3_REGION` | **Fallback only** - primary config in database |
| `catalog.name` | `CATALOG_NAME` | Iceberg catalog name |
| `catalog.db_backend` | `CATALOG_DB_BACKEND` | Default: postgresql |
| `catalog.pg_host` | `CATALOG_PG_HOST` | Iceberg catalog DB host |
| `catalog.pg_port` | `CATALOG_PG_PORT` | Iceberg catalog DB port (5432) |
| `catalog.pg_database` | `CATALOG_PG_DATABASE` | Iceberg catalog DB name |
| `catalog.pg_user` | `CATALOG_PG_USER` | Iceberg catalog DB user |
| `catalog.pg_password` | `CATALOG_PG_PASSWORD` | Iceberg catalog DB password |

**Note:** S3 bucket configuration should be managed via the `storage_buckets` table in the Supabase database. Environment variables are only used as fallback for initial setup.

**Important:** Storage operations (browsing, connectivity tests) require bucket-specific credentials configured in the database. Operations will fail with a clear error message if `access_key_id` and `secret_access_key` are not set for the bucket. There is no automatic fallback to environment variables for security reasons.

### 5.3 Code Examples

#### Python Backend Usage

```python
from config.settings import get_hybrid_loader, is_feature_enabled, ConfigSource

# Get the hybrid loader
loader = get_hybrid_loader()

# Get a configuration value with default
endpoint = loader.get("s3.endpoint", default="http://localhost:9000")

# Bypass cache for fresh value
fresh_endpoint = loader.get("s3.endpoint", bypass_cache=True)

# Get value with source information (for debugging/auditing)
config_value = loader.get_with_source("s3.endpoint", default="http://localhost:9000")
print(f"Value: {config_value.value}")
print(f"Source: {config_value.source}")  # ConfigSource.DATABASE, ENVIRONMENT, DEFAULT, or CACHE
print(f"Env var: {config_value.env_var}")  # e.g., "S3_ENDPOINT" if from environment

# Get all configuration sources for auditing
all_sources = loader.get_all_sources()
for key, cv in all_sources.items():
    if cv.source == ConfigSource.ENVIRONMENT:
        print(f"Warning: {key} using env fallback")

# Check if a feature is enabled
if is_feature_enabled("new_dashboard"):
    # Render new dashboard
    pass
else:
    # Render old dashboard
    pass

# Invalidate cache after programmatic update
loader.invalidate_cache("s3.endpoint")
```

#### Fallback Logging

The configuration system automatically logs when fallback occurs:

```
DEBUG: Config 's3.endpoint' loaded from database
WARNING: Config 'catalog.name' not found in database, using environment variable fallback
WARNING: Config 'custom.setting' not found in database or environment, using default: None
WARNING: Feature flag 'auth_enabled' loaded from environment (FEATURE_AUTH_ENABLED=False) because database is unavailable
```

Monitor these warnings to detect configuration drift between database and `.env` file.

#### TypeScript Frontend Usage

```typescript
import {
  getConfigItem,
  listConfigs,
  updateConfig,
  getFeatureFlag,
  toggleFeatureFlag,
  reloadConfig,
} from "@/lib/api";

// Get a single config
const result = await getConfigItem("s3.endpoint", "production");
if (result.data) {
  console.log(result.data.config_value);
}

// Check feature flag
const flag = await getFeatureFlag("new_dashboard");
if (flag.data?.enabled) {
  // Show new UI
}

// Toggle feature flag
await toggleFeatureFlag("maintenance_mode");
```

---

## 6. Feature Flags

### 6.1 Built-in Flags

| Flag Key | Default | Description |
|----------|---------|-------------|
| `auth_enabled` | `false` | Enable authentication (requires Supabase configuration) |
| `functions_enabled` | `false` | Enable Functions module (playground, saved functions, code execution) |
| `event_hub_enabled` | `false` | Enable Event Hub real-time event publishing via Valkey Streams. See [Event Hub](event-hub.md). |
| `dark_mode` | `true` | Enable dark mode UI theme |
| `experimental_features` | `false` | Enable experimental features |
| `maintenance_mode` | `false` | Put application in maintenance mode |
| `api_rate_limiting` | `true` | Enable API rate limiting |

**Important**: The `auth_enabled` flag controls platform-wide authentication. When disabled (default), all endpoints are accessible anonymously with full permissions. When enabled, users must authenticate via Supabase and permissions are enforced based on their role and group memberships.

**Per-Module Authentication**: When `auth_enabled` is true, administrators can configure individual modules to allow public access (no authentication required) while keeping other modules protected. See [Authentication - Endpoint Security](authentication.md#endpoint-security-per-module-authentication) for details.

**Important**: The `functions_enabled` flag must be enabled to use the Functions module. All `/functions/*` endpoints return 404 when disabled. See [docs/functions.md](functions.md) for setup instructions.

**Important**: The `event_hub_enabled` flag must be enabled to publish events and access Event Hub endpoints. When disabled, catalog operations skip event publishing and `/event-hub/*` endpoints return 404. See [docs/event-hub.md](event-hub.md) for setup instructions.

### 6.2 Usage Patterns

#### Backend: Guard Feature Code

```python
from config.settings import is_feature_enabled

def process_data():
    if is_feature_enabled("experimental_optimizer"):
        return experimental_optimize(data)
    else:
        return stable_optimize(data)
```

#### Backend: Strict Mode for Security-Critical Flags

For security-critical flags where falling back to environment variables could be dangerous, use strict mode. This raises an error instead of silently falling back if the database is unavailable.

```python
from config.settings import is_feature_enabled, is_feature_enabled_strict

# Non-strict (default) - falls back to env with warning logged
auth_enabled = is_feature_enabled("auth_enabled")

# Strict mode - raises RuntimeError if DB unavailable
try:
    auth_enabled = is_feature_enabled("auth_enabled", strict=True)
except RuntimeError as e:
    # Handle database unavailability
    logger.critical(f"Cannot determine auth state: {e}")
    raise

# Convenience wrapper for strict mode
auth_enabled = is_feature_enabled_strict("auth_enabled")
```

**When to Use Strict Mode:**
- Security-critical flags (authentication, authorization)
- Flags that control access to sensitive data
- Production environments where env fallback could cause security issues

#### Backend: Feature-Gated Endpoint

```python
from fastapi import HTTPException
from config.settings import is_feature_enabled

@router.get("/experimental/analyze")
def experimental_analyze():
    if not is_feature_enabled("experimental_features"):
        raise HTTPException(status_code=403, detail="Experimental features are disabled")
    return {"result": "analysis"}
```

### 6.3 Best Practices for Feature Flags

1. **Naming Convention**: Use `snake_case` for flag keys (e.g., `new_dashboard`, `api_v2`)
2. **Short-Lived Flags**: Remove flags after feature is stable (avoid flag debt)
3. **Document Flags**: Always provide a description when creating flags
4. **Metadata**: Use metadata for rollout percentages or user targeting info

---

## 7. Best Practices for New Features

### 7.1 Configuration Key Naming

```
<category>.<subcategory>.<setting>
```

**Examples:**
- `s3.endpoint` - S3 storage endpoint
- `catalog.pg_host` - PostgreSQL host for catalog
- `ui.theme.default` - Default UI theme
- `api.rate_limit.requests_per_minute` - API rate limit

### 7.2 When to Use Database vs Environment Variables

| Use Database | Use Environment Variables |
|--------------|--------------------------|
| Values that change at runtime | Bootstrap configuration |
| Per-environment settings | Secrets (initial setup) |
| Feature flags | Container orchestration vars |
| Values needing audit trail | CI/CD pipeline vars |

### 7.3 Secret Handling

1. **Mark secrets when creating**: Set `is_secret: true`
2. **Never log secret values**: System masks them automatically
3. **Initial secrets in .env**: Bootstrap secrets via environment variables
4. **Rotate secrets**: Update via API, cache auto-invalidates

### 7.4 Adding Configuration for a New Feature

#### Step 1: Define Configuration Keys

```python
NEW_FEATURE_CONFIGS = {
    "myfeature.enabled": {
        "default": False,
        "description": "Enable my new feature",
        "is_secret": False,
    },
    "myfeature.api_key": {
        "default": "",
        "description": "API key for external service",
        "is_secret": True,
    },
}
```

#### Step 2: Add to Key Mapping (if using env fallback)

```python
# In config/settings.py, add to CONFIG_KEY_MAPPING
CONFIG_KEY_MAPPING = {
    # ... existing mappings
    "myfeature.enabled": "MYFEATURE_ENABLED",
    "myfeature.api_key": "MYFEATURE_API_KEY",
}
```

#### Step 3: Use in Code

```python
from config.settings import get_hybrid_loader

loader = get_hybrid_loader()
enabled = loader.get("myfeature.enabled", default=False)
api_key = loader.get("myfeature.api_key", default="")

if enabled:
    # Use feature
    pass
```

---

## 8. Migration Guide

### 8.1 Migrating from .env to Database

```bash
# 1. Ensure PostgreSQL is running
docker compose up -d postgres

# 2. Run migration script
python scripts/migrate_config_to_db.py --environment production

# 3. Verify migration
curl http://localhost:8000/config/v2/status
```

### 8.2 Using the Migration Script

```bash
# Dry run to see what would be migrated
python scripts/migrate_config_to_db.py --dry-run

# Migrate to specific environment
python scripts/migrate_config_to_db.py --environment staging

# Use custom .env file
python scripts/migrate_config_to_db.py --env-file /path/to/.env
```

---

## 9. Authentication Configuration

Authentication is controlled by the `auth_enabled` feature flag. When enabled, the platform requires Supabase GoTrue configuration.

### 9.1 Required Environment Variables

```bash
# Supabase GoTrue URL
SUPABASE_URL=http://192.168.1.18:9999

# Supabase anonymous key for client-side auth
SUPABASE_ANON_KEY=your-anon-key

# Supabase service role key for server-side operations
SUPABASE_SERVICE_KEY=your-service-key

# JWT secret for token validation (REQUIRED when auth enabled)
# Must be at least 32 characters and match Supabase config
# Generate with: openssl rand -base64 32
# WARNING: Do not use placeholder values in production!
SUPABASE_JWT_SECRET=

# CORS Configuration (comma-separated list of allowed origins)
CORS_ALLOWED_ORIGINS=http://192.168.1.18:3000,http://localhost:3000
CORS_ALLOW_CREDENTIALS=true
```

### 9.1.1 CORS Configuration

CORS controls which browser origins can access the API. The configuration is loaded from environment variables at startup.

| Variable | Default | Description |
|----------|---------|-------------|
| `CORS_ALLOWED_ORIGINS` | `localhost:3000,127.0.0.1:3000` | Comma-separated list of allowed origins |
| `CORS_ALLOW_CREDENTIALS` | `true` | Allow credentials (cookies, auth headers) |

**Production Example:**
```bash
CORS_ALLOWED_ORIGINS=https://catalyst.example.com
```

**Why API Proxy for Auth:**

The UI proxies all authentication requests through the API (`/auth/login`, `/auth/refresh`, `/auth/user`) instead of calling Supabase GoTrue directly. This:
- Avoids CORS issues (API handles CORS, server-to-server calls to GoTrue don't need CORS)
- Centralizes authentication flow
- Allows request logging and rate limiting

This is implemented in `ui/src/lib/supabase/client.ts` using a custom fetch wrapper.

### 9.2 Enabling Authentication

**Via API:**
```bash
curl -X POST http://localhost:8000/config/v2/flags/auth_enabled/toggle
```

**Via SQL:**
```sql
UPDATE feature_flags SET enabled = true WHERE flag_key = 'auth_enabled';
```

**Via Environment Variable (fallback when database unavailable):**
```bash
FEATURE_AUTH_ENABLED=true
```

### 9.3 Creating the Initial Admin User

**Self-service signup is disabled by default** for security. Use the setup script to create the initial Super Admin during deployment:

```bash
# Interactive
./docker/scripts/create-admin-user.sh

# Non-interactive (for automation)
./docker/scripts/create-admin-user.sh admin@example.com "SecurePassword123!"

# Using environment variables
ADMIN_EMAIL=admin@example.com ADMIN_PASSWORD="SecurePassword123!" ./docker/scripts/create-admin-user.sh
```

The script will:
1. Create the user in Supabase GoTrue (via admin API)
2. Sync the user to the Catalyst database
3. Grant Super Admin privileges

**First User Logic:** If the Catalyst `users` table is empty when a user first logs in, that user automatically becomes a Super Admin.

**Super Admin Capabilities:**
- Manage other users
- Assign roles and groups
- Create service accounts
- Access all platform features

**To Enable Self-Service Signup (not recommended for production):**
```bash
# In .env
SUPABASE_DISABLE_SIGNUP=false
# Then restart Supabase
docker compose restart supabase-auth
```

### 9.4 Auth Configuration Hierarchy

```
1. Feature flag in database (auth_enabled)
   ↓ (if unavailable)
2. Environment variable (FEATURE_AUTH_ENABLED)
   ↓ (if not set)
3. Default: false (auth disabled)
```

### 9.5 JWT Validation Details

The API validates JWT tokens using the Supabase JWT secret. It handles both standard Supabase tokens and tokens without the `aud` claim:

```python
# First try with audience validation
jwt.decode(token, secret, algorithms=["HS256"], audience="authenticated")

# If that fails, try without audience validation
jwt.decode(token, secret, algorithms=["HS256"], options={"verify_aud": False})
```

### 9.6 Troubleshooting Authentication

**Symptom:** Login returns 401 "Invalid or expired token"

```bash
# Check if auth is enabled
curl http://localhost:8000/auth/status

# Check Supabase health
curl http://localhost:8000/auth/supabase/health

# Verify JWT secret matches between API and Supabase
# (the secret must be exactly the same)
```

**Symptom:** CORS errors when logging in

The UI should use the API proxy endpoints (`/auth/login`, `/auth/refresh`) instead of calling Supabase directly. The proxy handles CORS headers automatically.

**Symptom:** User not syncing to database

```bash
# Check Supabase PostgreSQL connectivity (port 5433, NOT 5432)
psql -h localhost -p 5433 -U supabase -d supabase -c "SELECT * FROM users;"

# Verify the auth tables exist in Supabase database
psql -h localhost -p 5433 -U supabase -d supabase -c "\dt"
# Should show: users, roles, groups, role_permissions, storage_buckets, etc.
```

**Note:** Application data (users, config, etc.) is in the Supabase database (port 5433), NOT the Iceberg catalog database (port 5432).

---

## 10. Valkey Configuration

Valkey is a Redis-compatible in-memory data store used for distributed state management. It is configured via the `ValkeyConfig` dataclass in `config/settings.py`.

### 10.1 Connection Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `VALKEY_HOST` | `localhost` | Server hostname |
| `VALKEY_PORT` | `6379` | Server port |
| `VALKEY_DB` | `0` | Database number (0-15) |
| `VALKEY_PASSWORD` | *(empty)* | Authentication password (optional) |
| `VALKEY_MAX_CONNECTIONS` | `20` | Connection pool max size |

Additional hardcoded connection parameters:

| Parameter | Value | Description |
|-----------|-------|-------------|
| `socket_timeout` | 5.0s | Timeout for socket operations |
| `socket_connect_timeout` | 5.0s | Timeout for initial connection |
| `retry_on_timeout` | `true` | Auto-retry on timeout errors |
| `decode_responses` | `true` | Return strings instead of bytes |

### 10.2 Feature Toggles

Feature toggles allow gradual rollout of Valkey-backed features. When a feature toggle is disabled, the corresponding feature falls back to an in-memory implementation.

| Variable | Default | Description |
|----------|---------|-------------|
| `VALKEY_ENABLED` | `true` | Master switch for all Valkey features |
| `VALKEY_RATE_LIMIT_ENABLED` | `true` | Distributed rate limiting |
| `VALKEY_CIRCUIT_BREAKER_ENABLED` | `true` | Distributed circuit breaker state |
| `VALKEY_SESSION_ENABLED` | `false` | Distributed sessions (future) |
| `VALKEY_CACHE_ENABLED` | `false` | Query result caching (future) |

### 10.3 TTL Settings

| Variable | Default | Description |
|----------|---------|-------------|
| `VALKEY_SESSION_TTL` | `1800` (30 min) | Session storage TTL in seconds |
| `VALKEY_CACHE_TTL` | `300` (5 min) | Cache TTL in seconds |
| `VALKEY_RATE_LIMIT_WINDOW` | `60` (1 min) | Rate limit window in seconds |

### 10.4 Key Patterns

Valkey keys follow these patterns across features:

| Use Case | Key Pattern | Example |
|----------|-------------|---------|
| Rate limit (minute) | `ratelimit:minute:<key>` | `ratelimit:minute:user:abc123` |
| Rate limit (hour) | `ratelimit:hour:<key>` | `ratelimit:hour:ip:192.168.1.1` |
| Circuit breaker | `circuit:<name>` | `circuit:database` |
| Login failures | `login_lockout:failures:<email>` | `login_lockout:failures:user@example.com` |
| Login lock | `login_lockout:lock:<email>` | `login_lockout:lock:user@example.com` |
| Event Hub streams | `events:<stream>` | `events:catalog` (DB 1) |

**Source:** `core/valkey_client.py`

---

## 11. Rate Limiting Configuration

The API rate limiting middleware enforces per-user/IP request limits using a sliding window algorithm. When Valkey is available, limits are shared across all API workers. Otherwise, in-memory per-worker limits are used.

### 11.1 Default Limits

| Limit | Value | Scope |
|-------|-------|-------|
| Requests per minute | 300 | Per user ID (authenticated) or IP (unauthenticated) |
| Requests per hour | 3000 | Per user ID (authenticated) or IP (unauthenticated) |

### 11.2 Sliding Window Algorithm

**Valkey-backed (distributed):** Uses sorted sets with an atomic Lua script that:
1. Removes entries outside the time window (`ZREMRANGEBYSCORE`)
2. Counts current entries (`ZCARD`)
3. If under limit: adds entry with timestamp (`ZADD`) and sets TTL (`EXPIRE`)
4. If at limit: computes `retry_after` from the oldest entry

**In-memory fallback:** Stores request timestamps in Python lists per key. Limits are per-worker only (not shared across uvicorn workers). Cleanup runs every 1000 requests.

### 11.3 Response Headers

Every allowed response includes rate limit headers:

| Header | Description |
|--------|-------------|
| `X-RateLimit-Limit-Minute` | Configured limit per minute |
| `X-RateLimit-Limit-Hour` | Configured limit per hour |
| `X-RateLimit-Remaining-Minute` | Remaining requests this minute |
| `X-RateLimit-Remaining-Hour` | Remaining requests this hour |

Rejection responses (HTTP 429) also include:

| Header | Description |
|--------|-------------|
| `Retry-After` | Seconds until the rate limit resets |
| `X-RateLimit-Reset` | Unix timestamp when the limit resets |

### 11.4 Excluded Endpoints

These endpoints bypass rate limiting entirely:

| Endpoint | Method |
|----------|--------|
| `/health` | All |
| `/metrics` | All |
| `/docs` | All |
| `/openapi.json` | All |
| `/redoc` | All |
| `/auth/status` | All |
| `/auth/sync` | All |
| `/auth/me` | All |
| `/infrastructure/status` | GET only |
| `/infrastructure/stacks` | GET only |
| `/infrastructure/containers` | GET only |
| `/config/v2/flags` | GET only |

OPTIONS (preflight) requests are also excluded.

**Source:** `api/middleware/rate_limit.py`

See also: [Authentication - Rate Limiting](authentication.md#rate-limiting)

---

## 12. Circuit Breaker Configuration

Circuit breakers prevent cascade failures to downstream services (e.g., databases). Configuration is via environment variables read at instantiation time.

### 12.1 Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `CIRCUIT_FAILURE_THRESHOLD` | `5` | Failures within window before circuit opens |
| `CIRCUIT_RECOVERY_TIMEOUT` | `30` | Seconds in OPEN state before transitioning to HALF_OPEN |
| `CIRCUIT_SUCCESS_THRESHOLD` | `3` | Consecutive successes in HALF_OPEN before closing |
| `CIRCUIT_FAILURE_WINDOW` | `60` | Time window (seconds) for counting failures |

### 12.2 State Transitions

```
CLOSED ──[failures >= failure_threshold within failure_window]──► OPEN
OPEN ────[elapsed >= recovery_timeout]──────────────────────────► HALF_OPEN
HALF_OPEN ──[successes >= success_threshold]────────────────────► CLOSED
HALF_OPEN ──[any failure]───────────────────────────────────────► OPEN
```

**Behavior details:**
- **CLOSED → OPEN**: Failure count resets if time since last failure exceeds `failure_window`
- **OPEN → HALF_OPEN**: Checked on every `allow_request()` call
- **HALF_OPEN → CLOSED**: After `success_threshold` consecutive successes
- **CLOSED on success**: Resets `failure_count` to 0

### 12.3 Distributed State (Valkey)

When `VALKEY_CIRCUIT_BREAKER_ENABLED=true` and Valkey is reachable, circuit breaker state is stored in Valkey hash keys:

| Hash Key | Fields | TTL |
|----------|--------|-----|
| `circuit:<name>` | `state`, `failures`, `successes`, `opened_at` | `recovery_timeout * 2` |

When Valkey is unavailable, the distributed breaker returns `CLOSED` (fail-open, allows requests to proceed) and falls back to in-memory state.

### 12.4 Status Response

```json
{
  "name": "database",
  "state": "closed",
  "failure_count": 0,
  "success_count": 0,
  "retry_after": null,
  "distributed": true,
  "config": {
    "failure_threshold": 5,
    "recovery_timeout": 30,
    "success_threshold": 3
  }
}
```

**Source:** `core/circuit_breaker.py`

See also: [Architecture - Circuit Breaker State Machine](architecture.md#circuit-breaker-state-machine)

---

## 13. Shield Configuration

Shield is the Go-based data policy engine. See [Architecture - Shield Microservice](architecture.md#shield-microservice) for details.

### 13.1 Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgres://postgres:postgres@localhost:5433/postgres` | PostgreSQL connection (Supabase App DB) |
| `PORT` | `8818` | Shield HTTP service port |
| `CACHE_TTL` | `300` | Policy cache TTL in seconds (5 minutes) |
| `SUPABASE_JWT_SECRET` | *(required)* | JWT secret for management API auth |
| `AUDIT_BATCH_SIZE` | `50` | Audit log entries to batch before flushing |
| `AUDIT_FLUSH_SECONDS` | `5` | Maximum seconds between audit batch flushes |
| `MASKING_HASH_SALT` | `catalyst-default-salt` | Salt for hash masking function |

### 13.2 Rust Flight Shield Client

The Rust Flight server connects to Shield via HTTP. Configuration:

| Variable | Default | Description |
|----------|---------|-------------|
| `SHIELD_URL` | `http://localhost:8818` | Shield service URL |
| `SHIELD_ENABLED` | `false` | Enable policy evaluation in query path |

When `SHIELD_ENABLED=false`, the Rust Flight server executes queries without policy evaluation.

**Source:** `shield/config/config.go`, `rust-flight/src/config.rs`

---

## 14. File Reference

### Backend Files

| File | Purpose |
|------|---------|
| `core/config_repository.py` | Database operations for configs, flags, audit |
| `config/settings.py` | HybridConfigLoader, PlatformConfig, and helper functions |
| `api/routes/config_v2.py` | REST API endpoints |
| `models/config.py` | Pydantic models for request/response |
| `docker/supabase/init/01-catalyst-app-schema.sql` | All application schemas (config, auth, BI, gists, etc.) |
| `scripts/migrate_config_to_db.py` | Migration script |

### Authentication Files

| File | Purpose |
|------|---------|
| `api/routes/auth.py` | Authentication proxy endpoints |
| `api/routes/endpoint_security.py` | Per-module authentication policy endpoints |
| `api/middleware/auth.py` | JWT/API key validation middleware |
| `core/auth_repository.py` | User/role/group database operations |
| `core/endpoint_security_repository.py` | Endpoint policy database operations |
| `core/supabase_client.py` | Supabase GoTrue client |
| `core/permissions.py` | Permission constants and helpers |
| `models/auth.py` | Auth-related Pydantic models |
| `models/endpoint_security.py` | Endpoint policy Pydantic models |
| `docker/supabase/init/01-catalyst-app-schema.sql` | Auth schema (part of consolidated app schema) |
| `docker/supabase/init/03-endpoint-security-schema.sql` | Endpoint security schema |

### Storage Files

| File | Purpose |
|------|---------|
| `core/storage_repository.py` | S3 bucket database operations |
| `api/routes/storage.py` | Storage API endpoints |
| `docker/supabase/init/02-storage-schema.sql` | Multi-bucket storage schema |

**Note:** Application schemas are consolidated in the Supabase database (port 5433). The Iceberg catalog database (port 5432) only contains `docker/postgres/init/01-init-catalog.sql` for PyIceberg metadata.

### Frontend Files

| File | Purpose |
|------|---------|
| `ui/src/types/config.ts` | TypeScript interfaces |
| `ui/src/lib/api.ts` | API client functions |
| `ui/src/components/config/config-list.tsx` | Config CRUD UI |
| `ui/src/components/config/feature-flags.tsx` | Feature flags UI |
| `ui/src/components/config/config-history.tsx` | Version history UI |
| `ui/src/components/config/audit-log.tsx` | Audit log viewer |

### Frontend Authentication Files

| File | Purpose |
|------|---------|
| `ui/src/components/auth/auth-provider.tsx` | AuthContext and useAuth hook |
| `ui/src/components/auth/permission-gate.tsx` | Conditional rendering by permission |
| `ui/src/components/security/endpoint-security.tsx` | Per-module auth policy UI |
| `ui/src/lib/supabase/client.ts` | Supabase client singleton |
| `ui/src/lib/endpoint-security-api.ts` | Endpoint security API client |
| `ui/src/types/auth.ts` | Auth TypeScript interfaces |
| `ui/src/types/endpoint-security.ts` | Endpoint security TypeScript types |
| `ui/src/app/login/page.tsx` | Login page |

---

## 11. Troubleshooting

### Database Connection Issues

**Symptom:** `db_available: false` in status

```bash
# Verify Supabase database is running (application data)
docker ps | grep catalyst-supabase-db

# Test Supabase connection (port 5433)
psql -h localhost -p 5433 -U supabase -d supabase -c "SELECT 1"

# Check environment variables
cat .env | grep APP_DB

# For Iceberg catalog issues (port 5432):
docker ps | grep catalyst-postgres
psql -h localhost -p 5432 -U catalyst -d iceberg_catalog -c "SELECT 1"
cat .env | grep CATALOG_PG
```

**Note:** Configuration and auth data are in Supabase (5433). Iceberg metadata is in PostgreSQL (5432).

### Cache Not Updating

**Solution:**
```bash
# Invalidate all cache
curl -X POST http://localhost:8000/config/v2/reload

# Or invalidate specific key
curl -X POST "http://localhost:8000/config/v2/reload?key=s3.endpoint"
```

### Configuration Not Found

```bash
# List all configs to verify key exists
curl "http://localhost:8000/config/v2?environment=production" | jq '.configs[].config_key'
```

---

**Document Maintainer:** Catalyst Platform Team
**Review Cycle:** Quarterly
