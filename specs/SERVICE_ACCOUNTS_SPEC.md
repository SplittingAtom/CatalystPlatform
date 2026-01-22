# Service Accounts Specification for Catalyst Data Platform

**Version:** 1.0
**Date:** 2026-01-20
**Status:** Draft
**Authors:** Architect, Planner, Security Reviewer Agents

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Use Cases](#use-cases)
3. [System Architecture](#system-architecture)
4. [Data Model](#data-model)
5. [API Design](#api-design)
6. [Permission Model](#permission-model)
7. [Security Requirements](#security-requirements)
8. [Implementation Phases](#implementation-phases)
9. [Testing Strategy](#testing-strategy)
10. [Rollout Plan](#rollout-plan)

---

## Executive Summary

This specification defines a comprehensive service account system for Catalyst Data Platform to support non-human identities. The primary consumers are:

- **AI Applications**: LangChain, CrewAI, custom ML pipelines needing data access
- **CI/CD Pipelines**: GitHub Actions, GitLab CI, Jenkins automating data workflows
- **ETL Jobs**: Airflow, Prefect, custom scripts ingesting and transforming data
- **External BI Tools**: Tableau, Superset, Metabase querying Iceberg tables

### Key Capabilities

| Capability | Description |
|------------|-------------|
| API Key Authentication | Secure programmatic access via `X-API-Key` header |
| Data-Level Scoping | Fine-grained access control at database/schema/table level |
| Key Rotation | Zero-downtime key rotation with grace periods |
| Rate Limiting | Per-account request throttling with configurable limits |
| Audit Logging | Comprehensive activity tracking for security and compliance |
| IP Allowlisting | Restrict access to trusted IP ranges |

---

## Use Cases

### UC-1: AI Application Data Access

**Actor:** AI/ML Application (e.g., RAG pipeline)
**Goal:** Query Iceberg tables to retrieve context for LLM prompts

```
Flow:
1. AI app configured with service account API key (sk_live_...)
2. App sends query: POST /query/sql with X-API-Key header
3. API validates key, checks data scope permissions
4. Query executed against allowed tables
5. Results returned as JSON
6. Access logged for audit
```

**Scope Required:** Read access to specific databases/schemas containing knowledge base

### UC-2: CI/CD Pipeline Data Ingestion

**Actor:** GitHub Actions workflow
**Goal:** Ingest transformed data into bronze/silver tables

```
Flow:
1. Workflow triggered on merge to main
2. Pipeline fetches API key from GitHub Secrets
3. Sends: POST /ingest/{db}/{schema}/{table}/csv with X-API-Key
4. API validates key, checks write scope
5. Data ingested into Iceberg table
6. Pipeline receives success/failure response
```

**Scope Required:** Write access to target database/schema

### UC-3: Scheduled ETL Job

**Actor:** Airflow DAG
**Goal:** Run nightly data transformations

```
Flow:
1. DAG scheduled at 02:00 UTC
2. Task 1: Query source tables (read scope)
3. Task 2: Transform with Polars (wrangling session)
4. Task 3: Write to destination tables (write scope)
5. All operations use same service account key
```

**Scope Required:** Read on source, Write on destination

### UC-4: External BI Tool

**Actor:** Tableau Server
**Goal:** Live query dashboards against Iceberg tables

```
Flow:
1. Tableau configured with Catalyst API connection
2. Dashboard loads, triggers queries via API
3. API validates key, checks read scope per table
4. Query results returned for visualization
5. Rate limiting protects against runaway queries
```

**Scope Required:** Read-only access to gold tier tables

---

## System Architecture

### High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                              CLIENT APPLICATIONS                                     │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐  ┌───────────────┐  │
│  │   AI/ML Apps    │  │  CI/CD Pipeline │  │  Data ETL Jobs  │  │  External BI  │  │
│  │  (LangChain,    │  │  (GitHub Actions │  │  (Airflow,      │  │  (Tableau,    │  │
│  │   CrewAI)       │  │   GitLab CI)     │  │   Prefect)      │  │   Superset)   │  │
│  └────────┬────────┘  └────────┬────────┘  └────────┬────────┘  └───────┬───────┘  │
│           │                    │                    │                   │           │
└───────────┼────────────────────┼────────────────────┼───────────────────┼───────────┘
            │                    │                    │                   │
            │  X-API-Key: sk_live_abc123...          │                   │
            └──────────────────────────────┬──────────────────────────────┘
                                           │
                                           ▼
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                              API GATEWAY LAYER                                       │
│  ┌─────────────────────────────────────────────────────────────────────────────┐   │
│  │                        Rate Limiting Middleware                              │   │
│  │    ┌──────────────┐  ┌──────────────┐  ┌──────────────┐                     │   │
│  │    │ Per-Key Rate │  │ Per-IP Rate  │  │ Global Rate  │                     │   │
│  │    │   Limiter    │  │   Limiter    │  │   Limiter    │                     │   │
│  │    └──────────────┘  └──────────────┘  └──────────────┘                     │   │
│  └─────────────────────────────────────────────────────────────────────────────┘   │
│                                           │                                         │
│  ┌─────────────────────────────────────────────────────────────────────────────┐   │
│  │                     Authentication Middleware                                │   │
│  │    ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐   │   │
│  │    │ Revocation   │  │ API Key      │  │ Timing-Safe  │  │ Scope        │   │   │
│  │    │ Cache Check  │→ │ Validation   │→ │ Comparison   │→ │ Resolution   │   │   │
│  │    └──────────────┘  └──────────────┘  └──────────────┘  └──────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────────┘   │
│                                           │                                         │
│  ┌─────────────────────────────────────────────────────────────────────────────┐   │
│  │                      Data Access Layer                                       │   │
│  │    ┌──────────────┐  ┌──────────────┐  ┌──────────────┐                     │   │
│  │    │ Scope-Based  │  │ Query        │  │ Ingestion    │                     │   │
│  │    │ Authorization│  │ Execution    │  │ Processing   │                     │   │
│  │    └──────────────┘  └──────────────┘  └──────────────┘                     │   │
│  └─────────────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────────────┘
                                           │
          ┌────────────────────────────────┼────────────────────────────────┐
          │                                │                                │
          ▼                                ▼                                ▼
┌──────────────────┐            ┌──────────────────┐            ┌──────────────────┐
│   PostgreSQL     │            │   Redis          │            │   Iceberg/S3     │
│   ─────────────  │            │   ─────────────  │            │   ─────────────  │
│   • Service      │            │   • Rate Limit   │            │   • Data Tables  │
│     Accounts     │            │     Counters     │            │   • Parquet      │
│   • Data Scopes  │            │   • Revocation   │            │     Files        │
│   • Audit Logs   │            │     Cache        │            │                  │
│   • API Keys     │            │   • Session      │            │                  │
│     (hashed)     │            │     State        │            │                  │
└──────────────────┘            └──────────────────┘            └──────────────────┘
```

### Request Flow

```
┌─────────────────────────────────────────────────────────────────────────────────────┐
│                            REQUEST PROCESSING FLOW                                   │
└─────────────────────────────────────────────────────────────────────────────────────┘

    Client Request
         │
         ▼
    ┌─────────────────────┐
    │ 1. Extract API Key  │ ─── X-API-Key header
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Key Found │─────No────▶ Return 401 Unauthorized
         └─────┬─────┘
               │ Yes
               ▼
    ┌─────────────────────┐
    │ 2. Check Revocation │ ─── Redis cache (fast path)
    │    Cache            │
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Revoked?  │─────Yes───▶ Return 401 Key Revoked
         └─────┬─────┘
               │ No
               ▼
    ┌─────────────────────┐
    │ 3. Rate Limit Check │ ─── Redis counters
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Within    │─────No────▶ Return 429 Too Many Requests
         │ Limits?   │            + Retry-After header
         └─────┬─────┘
               │ Yes
               ▼
    ┌─────────────────────┐
    │ 4. Validate Key     │ ─── bcrypt verification (timing-safe)
    │    (Database)       │
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Valid?    │─────No────▶ Log failure, increment counter
         └─────┬─────┘             Return 401 Invalid Key
               │ Yes
               ▼
    ┌─────────────────────┐
    │ 5. Load Data Scopes │ ─── PostgreSQL + cache
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ 6. Check IP Allow   │ ─── Compare client IP
    │    List             │
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Allowed   │─────No────▶ Return 403 IP Not Allowed
         │ IP?       │
         └─────┬─────┘
               │ Yes
               ▼
    ┌─────────────────────┐
    │ 7. Extract Data     │ ─── Parse request path/body
    │    Context          │     (database, schema, table)
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ 8. Verify Data      │ ─── Check scope permissions
    │    Access           │
    └──────────┬──────────┘
               │
         ┌─────▼─────┐
         │ Access    │─────No────▶ Log denial, Return 403 Forbidden
         │ Granted?  │            "Access denied to database.schema.table"
         └─────┬─────┘
               │ Yes
               ▼
    ┌─────────────────────┐
    │ 9. Execute Request  │ ─── Query/Ingest/Transform
    └──────────┬──────────┘
               │
               ▼
    ┌─────────────────────┐
    │ 10. Audit Log       │ ─── PostgreSQL audit table
    └──────────┬──────────┘
               │
               ▼
         Return Response
         + Rate Limit Headers
```

---

## Data Model

### Database Schema

```sql
-- =============================================================================
-- SERVICE ACCOUNTS
-- =============================================================================

-- Environment-specific key prefixes
CREATE TYPE key_environment AS ENUM ('production', 'staging', 'development');

-- Extended service account table
CREATE TABLE service_accounts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL UNIQUE,
    description TEXT,

    -- Ownership and metadata
    owner_email VARCHAR(255) NOT NULL,
    owner_team VARCHAR(100),
    business_purpose TEXT NOT NULL,

    -- Status
    is_active BOOLEAN DEFAULT TRUE,
    revoked_at TIMESTAMPTZ,
    revoked_by UUID REFERENCES users(id),
    revoked_reason TEXT,

    -- Role assignment (inherits module-level permissions)
    role_id UUID REFERENCES roles(id),

    -- API Key (hashed)
    key_prefix VARCHAR(20) NOT NULL UNIQUE,
    key_hash VARCHAR(255) NOT NULL,
    key_environment key_environment DEFAULT 'production',
    key_version INTEGER DEFAULT 1,
    key_created_at TIMESTAMPTZ DEFAULT NOW(),

    -- Key rotation support
    previous_key_hash VARCHAR(255),
    previous_key_expires_at TIMESTAMPTZ,

    -- Rate limiting
    rate_limit_rpm INTEGER DEFAULT 1000,
    rate_limit_rph INTEGER DEFAULT 10000,
    rate_limit_rpd INTEGER DEFAULT 100000,

    -- IP restrictions
    allowed_ips INET[],
    allowed_cidrs CIDR[],

    -- Automatic expiration
    expires_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ,

    -- Timestamps
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    created_by UUID REFERENCES users(id),

    -- Constraints
    CONSTRAINT service_account_not_super_admin CHECK (TRUE), -- Enforced in app
    CONSTRAINT valid_rate_limits CHECK (
        rate_limit_rpm > 0 AND rate_limit_rph > 0 AND rate_limit_rpd > 0
    )
);

CREATE INDEX idx_sa_key_prefix ON service_accounts(key_prefix) WHERE is_active = TRUE;
CREATE INDEX idx_sa_owner ON service_accounts(owner_email);
CREATE INDEX idx_sa_expires ON service_accounts(expires_at) WHERE expires_at IS NOT NULL;

-- =============================================================================
-- DATA-LEVEL SCOPES
-- =============================================================================

CREATE TYPE scope_type AS ENUM ('database', 'schema', 'table');
CREATE TYPE scope_operation AS ENUM ('read', 'write', 'delete');

CREATE TABLE service_account_data_scopes (
    id SERIAL PRIMARY KEY,
    service_account_id UUID NOT NULL REFERENCES service_accounts(id) ON DELETE CASCADE,

    -- Scope hierarchy
    scope_type scope_type NOT NULL,
    database_name VARCHAR(255) NOT NULL,
    schema_name VARCHAR(255),        -- NULL for database scope
    table_name VARCHAR(255),         -- NULL for database/schema scope

    -- Operations allowed
    operations scope_operation[] NOT NULL DEFAULT '{}',

    -- Metadata
    created_at TIMESTAMPTZ DEFAULT NOW(),
    created_by UUID REFERENCES users(id),

    -- Constraints
    CONSTRAINT valid_scope_hierarchy CHECK (
        (scope_type = 'database' AND schema_name IS NULL AND table_name IS NULL) OR
        (scope_type = 'schema' AND schema_name IS NOT NULL AND table_name IS NULL) OR
        (scope_type = 'table' AND schema_name IS NOT NULL AND table_name IS NOT NULL)
    ),
    CONSTRAINT unique_scope UNIQUE (
        service_account_id, database_name, schema_name, table_name
    )
);

CREATE INDEX idx_scope_account ON service_account_data_scopes(service_account_id);
CREATE INDEX idx_scope_lookup ON service_account_data_scopes(database_name, schema_name, table_name);

-- =============================================================================
-- AUDIT LOGGING
-- =============================================================================

CREATE TABLE service_account_audit_log (
    id BIGSERIAL PRIMARY KEY,

    -- Identity
    service_account_id UUID NOT NULL REFERENCES service_accounts(id),

    -- Event details
    event_type VARCHAR(50) NOT NULL,
    -- Events: api_call, key_rotated, key_revoked, scope_granted,
    --         scope_denied, rate_limited, data_accessed, data_denied

    -- Request context
    request_id UUID,
    request_method VARCHAR(10),
    request_path VARCHAR(2000),
    response_status INTEGER,
    duration_ms INTEGER,

    -- Data access context
    database_name VARCHAR(255),
    schema_name VARCHAR(255),
    table_name VARCHAR(255),
    operation scope_operation,
    row_count INTEGER,
    query_hash VARCHAR(64),  -- SHA-256 of normalized query

    -- Client info
    ip_address INET,
    user_agent TEXT,

    -- Additional details
    details JSONB,

    -- Timestamp
    created_at TIMESTAMPTZ DEFAULT NOW()
) PARTITION BY RANGE (created_at);

-- Monthly partitions for efficient retention management
CREATE TABLE sa_audit_log_2026_01 PARTITION OF service_account_audit_log
    FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

CREATE INDEX idx_sa_audit_account ON service_account_audit_log(service_account_id, created_at DESC);
CREATE INDEX idx_sa_audit_event ON service_account_audit_log(event_type, created_at DESC);
CREATE INDEX idx_sa_audit_data ON service_account_audit_log(database_name, schema_name, table_name);

-- Immutable audit log (no updates or deletes allowed)
-- REVOKE UPDATE, DELETE ON service_account_audit_log FROM catalyst;

-- =============================================================================
-- FAILED ATTEMPTS TRACKING
-- =============================================================================

CREATE TABLE api_key_failed_attempts (
    id BIGSERIAL PRIMARY KEY,
    key_prefix VARCHAR(20),
    ip_address INET NOT NULL,
    attempt_count INTEGER DEFAULT 1,
    first_attempt TIMESTAMPTZ DEFAULT NOW(),
    last_attempt TIMESTAMPTZ DEFAULT NOW(),
    blocked_until TIMESTAMPTZ,

    UNIQUE(key_prefix, ip_address)
);

CREATE INDEX idx_failed_attempts_ip ON api_key_failed_attempts(ip_address);
CREATE INDEX idx_failed_attempts_blocked ON api_key_failed_attempts(blocked_until)
    WHERE blocked_until IS NOT NULL;
```

### Pydantic Models

```python
# models/auth.py additions

from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, validator
from datetime import datetime
from uuid import UUID

class KeyEnvironment(str, Enum):
    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"

class ScopeType(str, Enum):
    DATABASE = "database"
    SCHEMA = "schema"
    TABLE = "table"

class ScopeOperation(str, Enum):
    READ = "read"
    WRITE = "write"
    DELETE = "delete"

# -----------------------------------------------------------------------------
# Data Scopes
# -----------------------------------------------------------------------------

class DataScope(BaseModel):
    """Data-level permission scope for service accounts."""
    id: Optional[int] = None
    scope_type: ScopeType
    database_name: str
    schema_name: Optional[str] = None
    table_name: Optional[str] = None
    operations: list[ScopeOperation] = []
    created_at: Optional[datetime] = None

    @validator('schema_name', 'table_name', pre=True, always=True)
    def validate_hierarchy(cls, v, values):
        scope_type = values.get('scope_type')
        if scope_type == ScopeType.DATABASE:
            return None
        if scope_type == ScopeType.SCHEMA and values.get('table_name'):
            raise ValueError('table_name must be None for schema scope')
        return v

    class Config:
        use_enum_values = True

class DataScopeCreate(BaseModel):
    """Request to create a data scope."""
    scope_type: ScopeType
    database_name: str
    schema_name: Optional[str] = None
    table_name: Optional[str] = None
    operations: list[ScopeOperation]

# -----------------------------------------------------------------------------
# Rate Limits
# -----------------------------------------------------------------------------

class RateLimitConfig(BaseModel):
    """Rate limit configuration for service accounts."""
    requests_per_minute: int = Field(default=1000, ge=1, le=100000)
    requests_per_hour: int = Field(default=10000, ge=1, le=1000000)
    requests_per_day: int = Field(default=100000, ge=1, le=10000000)

# -----------------------------------------------------------------------------
# Service Account
# -----------------------------------------------------------------------------

class ServiceAccountCreate(BaseModel):
    """Request to create a service account."""
    name: str = Field(..., min_length=3, max_length=100)
    description: Optional[str] = None
    owner_email: str
    owner_team: Optional[str] = None
    business_purpose: str
    role_id: Optional[UUID] = None
    key_environment: KeyEnvironment = KeyEnvironment.PRODUCTION
    rate_limits: Optional[RateLimitConfig] = None
    allowed_ips: Optional[list[str]] = None
    allowed_cidrs: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

class ServiceAccountUpdate(BaseModel):
    """Request to update a service account."""
    description: Optional[str] = None
    owner_email: Optional[str] = None
    owner_team: Optional[str] = None
    business_purpose: Optional[str] = None
    role_id: Optional[UUID] = None
    rate_limits: Optional[RateLimitConfig] = None
    allowed_ips: Optional[list[str]] = None
    allowed_cidrs: Optional[list[str]] = None
    expires_at: Optional[datetime] = None

class ServiceAccount(BaseModel):
    """Service account without sensitive data."""
    id: UUID
    name: str
    description: Optional[str]
    owner_email: str
    owner_team: Optional[str]
    business_purpose: str
    is_active: bool
    role_id: Optional[UUID]
    key_prefix: str
    key_environment: KeyEnvironment
    key_version: int
    key_created_at: datetime
    rate_limits: RateLimitConfig
    allowed_ips: Optional[list[str]]
    allowed_cidrs: Optional[list[str]]
    expires_at: Optional[datetime]
    last_used_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class ServiceAccountWithKey(ServiceAccount):
    """Service account with API key (returned only on creation/rotation)."""
    api_key: str
    warning: str = "This API key will only be shown once. Store it securely."

class ServiceAccountWithScopes(ServiceAccount):
    """Service account with data scopes."""
    scopes: list[DataScope] = []

# -----------------------------------------------------------------------------
# Key Rotation
# -----------------------------------------------------------------------------

class KeyRotationResponse(BaseModel):
    """Response from key rotation."""
    new_api_key: str
    new_key_prefix: str
    old_key_valid_until: datetime
    rotation_id: UUID
    warning: str = "The old key will remain valid until the specified time."

class KeyRotationComplete(BaseModel):
    """Request to complete key rotation early."""
    rotation_id: UUID
    reason: Optional[str] = None

# -----------------------------------------------------------------------------
# Audit Events
# -----------------------------------------------------------------------------

class AuditEventType(str, Enum):
    API_CALL = "api_call"
    KEY_CREATED = "key_created"
    KEY_ROTATED = "key_rotated"
    KEY_REVOKED = "key_revoked"
    SCOPE_GRANTED = "scope_granted"
    SCOPE_REVOKED = "scope_revoked"
    RATE_LIMITED = "rate_limited"
    DATA_ACCESSED = "data_accessed"
    DATA_DENIED = "data_denied"
    IP_BLOCKED = "ip_blocked"

class AuditLogEntry(BaseModel):
    """Audit log entry."""
    id: int
    service_account_id: UUID
    event_type: AuditEventType
    request_id: Optional[UUID]
    request_method: Optional[str]
    request_path: Optional[str]
    response_status: Optional[int]
    duration_ms: Optional[int]
    database_name: Optional[str]
    schema_name: Optional[str]
    table_name: Optional[str]
    operation: Optional[ScopeOperation]
    ip_address: Optional[str]
    user_agent: Optional[str]
    details: Optional[dict]
    created_at: datetime

class AuditLogQuery(BaseModel):
    """Query parameters for audit log."""
    event_types: Optional[list[AuditEventType]] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    database_name: Optional[str] = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)
```

---

## API Design

### Service Account Management

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| POST | `/auth/service-accounts` | Create service account | user_management:contributor |
| GET | `/auth/service-accounts` | List service accounts | user_management:reader |
| GET | `/auth/service-accounts/{id}` | Get service account | user_management:reader |
| PATCH | `/auth/service-accounts/{id}` | Update service account | user_management:contributor |
| DELETE | `/auth/service-accounts/{id}` | Soft-delete (revoke) | user_management:contributor |

### Key Management

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| POST | `/auth/service-accounts/{id}/rotate-key` | Rotate API key | user_management:contributor |
| POST | `/auth/service-accounts/{id}/complete-rotation` | End rotation grace period | user_management:contributor |
| POST | `/auth/service-accounts/{id}/emergency-revoke` | Immediate key revocation | super_admin |
| POST | `/auth/service-accounts/bulk-revoke` | Bulk revoke keys | super_admin |

### Data Scope Management

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| GET | `/auth/service-accounts/{id}/scopes` | List data scopes | user_management:reader |
| POST | `/auth/service-accounts/{id}/scopes` | Add data scope | user_management:contributor |
| DELETE | `/auth/service-accounts/{id}/scopes/{scope_id}` | Remove data scope | user_management:contributor |

### Audit & Monitoring

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| GET | `/auth/service-accounts/{id}/audit-log` | Get audit log | user_management:reader |
| GET | `/auth/service-accounts/{id}/usage-stats` | Get usage statistics | user_management:reader |
| GET | `/audit/export` | Export audit logs (SIEM) | super_admin |

### API Key Format

```
Format: sk_{environment}_{random}_{checksum}

Examples:
- Production: sk_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_x7
- Staging:    sk_test_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_y8
- Development: sk_dev_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_z9

Components:
- Prefix: sk_live_, sk_test_, sk_dev_
- Random: 32 characters (256 bits entropy, URL-safe base64)
- Checksum: 2 character CRC-8 for format validation
```

### Request/Response Examples

**Create Service Account:**

```bash
POST /auth/service-accounts
Authorization: Bearer <jwt_token>
Content-Type: application/json

{
    "name": "prod-ml-pipeline",
    "description": "Production ML feature pipeline",
    "owner_email": "ml-team@company.com",
    "owner_team": "Machine Learning",
    "business_purpose": "Extract features from gold tables for model training",
    "role_id": "uuid-of-data-engineer-role",
    "key_environment": "production",
    "rate_limits": {
        "requests_per_minute": 500,
        "requests_per_hour": 5000,
        "requests_per_day": 50000
    },
    "allowed_cidrs": ["10.0.0.0/8"],
    "expires_at": "2027-01-20T00:00:00Z"
}
```

**Response:**

```json
{
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "name": "prod-ml-pipeline",
    "description": "Production ML feature pipeline",
    "owner_email": "ml-team@company.com",
    "owner_team": "Machine Learning",
    "business_purpose": "Extract features from gold tables for model training",
    "is_active": true,
    "role_id": "uuid-of-data-engineer-role",
    "key_prefix": "sk_live_a1b2c3d4",
    "key_environment": "production",
    "key_version": 1,
    "key_created_at": "2026-01-20T12:00:00Z",
    "rate_limits": {
        "requests_per_minute": 500,
        "requests_per_hour": 5000,
        "requests_per_day": 50000
    },
    "allowed_cidrs": ["10.0.0.0/8"],
    "expires_at": "2027-01-20T00:00:00Z",
    "created_at": "2026-01-20T12:00:00Z",
    "updated_at": "2026-01-20T12:00:00Z",
    "api_key": "sk_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_x7",
    "warning": "This API key will only be shown once. Store it securely."
}
```

**Add Data Scope:**

```bash
POST /auth/service-accounts/550e8400-e29b-41d4-a716-446655440000/scopes
Authorization: Bearer <jwt_token>
Content-Type: application/json

{
    "scope_type": "schema",
    "database_name": "analytics",
    "schema_name": "gold",
    "operations": ["read"]
}
```

**Using the API Key:**

```bash
POST /query/sql
X-API-Key: sk_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_x7
Content-Type: application/json

{
    "sql": "SELECT * FROM analytics.gold.user_features LIMIT 1000"
}
```

**Response Headers (Rate Limiting):**

```
HTTP/1.1 200 OK
X-RateLimit-Limit: 500
X-RateLimit-Remaining: 499
X-RateLimit-Reset: 1706788860
X-Request-ID: req_123abc
```

---

## Permission Model

### Scope Hierarchy

```
                      ┌─────────────────┐
                      │   ALL ACCESS    │  ← No scopes configured
                      │  (legacy mode)  │    (backward compatible)
                      └────────┬────────┘
                               │
              ┌────────────────┼────────────────┐
              │                │                │
              ▼                ▼                ▼
       ┌──────────────┐ ┌──────────────┐ ┌──────────────┐
       │   Database   │ │   Database   │ │   Database   │
       │  analytics   │ │    sales     │ │   ml_data    │
       │   (scope)    │ │   (scope)    │ │   (scope)    │
       └──────┬───────┘ └──────────────┘ └──────┬───────┘
              │                                  │
     ┌────────┼────────┐                ┌────────┼────────┐
     │        │        │                │        │        │
     ▼        ▼        ▼                ▼        ▼        ▼
  ┌──────┐ ┌──────┐ ┌──────┐       ┌──────┐ ┌──────┐ ┌──────┐
  │bronze│ │silver│ │ gold │       │bronze│ │silver│ │ gold │
  │schema│ │schema│ │schema│       │schema│ │schema│ │schema│
  └──┬───┘ └──────┘ └──┬───┘       └──────┘ └──────┘ └──────┘
     │                 │
     │           ┌─────┴─────┐
     │           │           │
     ▼           ▼           ▼
  ┌──────┐  ┌──────────┐ ┌──────────┐
  │table1│  │user_feats│ │order_agg │
  │ DENY │  │  READ    │ │READ/WRITE│
  └──────┘  └──────────┘ └──────────┘
```

### Permission Resolution Algorithm

```python
def check_data_access(
    service_account_id: UUID,
    database: str,
    schema: str,
    table: str,
    operation: ScopeOperation
) -> bool:
    """
    Check if service account has access to perform operation on table.

    Resolution order (most specific wins):
    1. Table-level scope (explicit grant or deny)
    2. Schema-level scope
    3. Database-level scope
    4. No scopes = all access (backward compatible)
    """
    scopes = get_scopes_for_account(service_account_id)

    # No scopes configured = legacy all-access mode
    if not scopes:
        return True

    # Check table-level scope (most specific)
    table_scope = find_scope(scopes, database, schema, table, ScopeType.TABLE)
    if table_scope:
        return operation in table_scope.operations

    # Check schema-level scope
    schema_scope = find_scope(scopes, database, schema, None, ScopeType.SCHEMA)
    if schema_scope:
        return operation in schema_scope.operations

    # Check database-level scope
    db_scope = find_scope(scopes, database, None, None, ScopeType.DATABASE)
    if db_scope:
        return operation in db_scope.operations

    # No matching scope = deny
    return False
```

### Access Control Matrix

| Scope Level | Grants Access To |
|-------------|------------------|
| `database.* : read` | All schemas and tables in database (read only) |
| `database.schema.* : read,write` | All tables in schema (read and write) |
| `database.schema.table : read` | Single table (read only) |

### Deny Overrides

Table-level scopes can be used to deny access even when schema/database grants exist:

```sql
-- Service account has these scopes:
INSERT INTO service_account_data_scopes VALUES
    (1, 'sa-123', 'schema', 'analytics', 'gold', NULL, '{read}'),
    (2, 'sa-123', 'table', 'analytics', 'gold', 'pii_data', '{}');

-- Result:
-- analytics.gold.user_stats: READ allowed (schema scope)
-- analytics.gold.order_totals: READ allowed (schema scope)
-- analytics.gold.pii_data: DENIED (empty operations = no access)
```

---

## Security Requirements

### CRITICAL (Must Have Before Production)

| ID | Requirement | Description |
|----|-------------|-------------|
| SEC-1 | Rate Limiting | Per-key (default 1000/min), per-IP (10 failures/min), global limits |
| SEC-2 | Timing Attack Prevention | Constant-time key validation using dummy hash for non-existent keys |
| SEC-3 | Brute Force Protection | Progressive lockout (5→10→20→50 failures = 1min→5min→1hr→24hr block) |
| SEC-4 | Revocation Cache | Redis-backed cache for immediate key invalidation (<60s propagation) |
| SEC-5 | Data Scope Enforcement | All data endpoints must validate scopes before query execution |
| SEC-6 | HTTPS Enforcement | Reject API key requests over non-HTTPS connections |

### HIGH (Within 30 Days)

| ID | Requirement | Description |
|----|-------------|-------------|
| SEC-7 | Key Rotation Grace Period | Support both old and new keys during 24-hour rotation window |
| SEC-8 | IP Allowlisting | Restrict service accounts to trusted IP ranges |
| SEC-9 | Enhanced Audit Logging | Log all data access with query hash, row count, duration |
| SEC-10 | Audit Log Immutability | No UPDATE/DELETE on audit tables |
| SEC-11 | Failed Attempt Tracking | Log and alert on suspicious validation patterns |

### MEDIUM (Within 90 Days)

| ID | Requirement | Description |
|----|-------------|-------------|
| SEC-12 | Key Checksums | Add CRC-8 checksum to reject malformed keys without DB lookup |
| SEC-13 | Anomaly Detection | Baseline usage patterns, alert on deviations |
| SEC-14 | SIEM Integration | Export audit logs in JSON Lines format with signatures |
| SEC-15 | Compliance Features | Access reviews, recertification workflows, SOC 2 alignment |

### Implementation Details

#### Timing-Safe Key Validation

```python
import secrets
import bcrypt

DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt()).decode()

def validate_api_key_timing_safe(api_key: str) -> Optional[ServiceAccount]:
    """Validate API key with constant-time comparison."""
    prefix = extract_prefix(api_key)

    # Always query DB (prevents timing leak on prefix existence)
    result = db.execute(
        "SELECT id, key_hash FROM service_accounts WHERE key_prefix = %s AND is_active",
        (prefix,)
    ).fetchone()

    if result is None:
        # Use dummy hash to prevent timing attack
        bcrypt.checkpw(api_key.encode(), DUMMY_HASH.encode())
        return None

    account_id, stored_hash = result

    if bcrypt.checkpw(api_key.encode(), stored_hash.encode()):
        return get_service_account(account_id)

    return None
```

#### Rate Limiting with Redis

```python
from datetime import timedelta
import redis

class RateLimiter:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client

    async def check_rate_limit(
        self,
        key_prefix: str,
        limits: RateLimitConfig
    ) -> tuple[bool, dict]:
        """
        Check rate limits using sliding window.
        Returns (allowed, info).
        """
        now = int(time.time())
        minute_key = f"rl:{key_prefix}:min:{now // 60}"
        hour_key = f"rl:{key_prefix}:hr:{now // 3600}"
        day_key = f"rl:{key_prefix}:day:{now // 86400}"

        pipe = self.redis.pipeline()

        # Increment counters
        pipe.incr(minute_key)
        pipe.expire(minute_key, 120)  # 2 min expiry
        pipe.incr(hour_key)
        pipe.expire(hour_key, 7200)   # 2 hour expiry
        pipe.incr(day_key)
        pipe.expire(day_key, 172800)  # 2 day expiry

        results = pipe.execute()

        minute_count = results[0]
        hour_count = results[2]
        day_count = results[4]

        # Check limits
        if minute_count > limits.requests_per_minute:
            return False, {
                "limit": limits.requests_per_minute,
                "remaining": 0,
                "reset": (now // 60 + 1) * 60,
                "window": "minute"
            }

        if hour_count > limits.requests_per_hour:
            return False, {"window": "hour", ...}

        if day_count > limits.requests_per_day:
            return False, {"window": "day", ...}

        return True, {
            "limit": limits.requests_per_minute,
            "remaining": limits.requests_per_minute - minute_count,
            "reset": (now // 60 + 1) * 60
        }
```

#### Key Rotation with Grace Period

```python
async def rotate_key(
    account_id: UUID,
    grace_period_hours: int = 24
) -> KeyRotationResponse:
    """Rotate API key with grace period for old key."""

    # Generate new key
    new_key, new_prefix, new_hash = generate_api_key()
    rotation_id = uuid4()

    # Get current key for grace period
    account = get_service_account(account_id)

    # Update with new key, preserve old
    db.execute("""
        UPDATE service_accounts SET
            key_prefix = %s,
            key_hash = %s,
            key_version = key_version + 1,
            key_created_at = NOW(),
            previous_key_hash = key_hash,
            previous_key_expires_at = NOW() + INTERVAL '%s hours',
            updated_at = NOW()
        WHERE id = %s
    """, (new_prefix, new_hash, grace_period_hours, account_id))

    # Log rotation
    log_audit(AuditEventType.KEY_ROTATED, account_id, {
        "rotation_id": str(rotation_id),
        "grace_period_hours": grace_period_hours,
        "old_key_prefix": account.key_prefix,
        "new_key_prefix": new_prefix
    })

    return KeyRotationResponse(
        new_api_key=new_key,
        new_key_prefix=new_prefix,
        old_key_valid_until=datetime.utcnow() + timedelta(hours=grace_period_hours),
        rotation_id=rotation_id
    )

def validate_api_key_with_rotation(api_key: str) -> Optional[ServiceAccount]:
    """Validate API key, checking both current and rotated keys."""
    prefix = extract_prefix(api_key)

    # Try current key
    account = db.execute("""
        SELECT * FROM service_accounts
        WHERE key_prefix = %s AND is_active
    """, (prefix,)).fetchone()

    if account and bcrypt.checkpw(api_key.encode(), account.key_hash.encode()):
        return account

    # Try previous key (during rotation grace period)
    account = db.execute("""
        SELECT * FROM service_accounts
        WHERE previous_key_hash IS NOT NULL
        AND previous_key_expires_at > NOW()
        AND is_active
    """).fetchone()

    if account and bcrypt.checkpw(api_key.encode(), account.previous_key_hash.encode()):
        # Log that rotated key is being used
        log_audit(AuditEventType.API_CALL, account.id, {
            "using_rotated_key": True,
            "rotation_expires_at": str(account.previous_key_expires_at)
        })
        return account

    return None
```

---

## Implementation Phases

### Phase 1: Foundation (MVP)

**Duration:** 2-3 days
**Goal:** Data-level scoping without breaking existing functionality

**Tasks:**
1. Database migration for `service_account_data_scopes` table
2. Pydantic models for scopes (`DataScope`, `DataScopeCreate`)
3. Repository methods for scope CRUD
4. API endpoints for scope management
5. Unit tests for scope validation

**Deliverables:**
- [ ] SQL migration file
- [ ] Updated `models/auth.py`
- [ ] Updated `core/auth_repository.py`
- [ ] New endpoints in `api/routes/service_accounts.py`
- [ ] Tests: 80% coverage on new code

### Phase 2: Security Enforcement

**Duration:** 2-3 days
**Goal:** Runtime enforcement of scopes and rate limits

**Tasks:**
1. Implement scope checking middleware
2. Add rate limiting with Redis backend
3. Implement revocation cache
4. Add timing-safe key validation
5. Integration tests for enforcement

**Deliverables:**
- [ ] `core/rate_limiter.py`
- [ ] `api/middleware/rate_limit.py`
- [ ] `core/revocation_cache.py`
- [ ] Updated `api/middleware/auth.py`
- [ ] Integration tests for rate limiting

### Phase 3: Enhanced Audit Logging

**Duration:** 1-2 days
**Goal:** Comprehensive audit trail for compliance

**Tasks:**
1. Extend audit schema with data access fields
2. Add partitioned audit table
3. Implement audit log immutability
4. Add audit query endpoints
5. SIEM export endpoint

**Deliverables:**
- [ ] SQL migration for enhanced audit tables
- [ ] Updated audit logging in middleware
- [ ] New audit query endpoints
- [ ] Tests for audit functionality

### Phase 4: Admin UI

**Duration:** 2-3 days
**Goal:** Complete admin interface for service account management

**Tasks:**
1. Update TypeScript types for scopes
2. Build scope editor component
3. Build rate limit configuration component
4. Add activity dashboard
5. E2E tests for admin workflows

**Deliverables:**
- [ ] Updated `ui/src/types/auth.ts`
- [ ] `ui/src/components/service-accounts/scope-editor.tsx`
- [ ] `ui/src/components/service-accounts/rate-limit-config.tsx`
- [ ] `ui/src/components/service-accounts/activity-dashboard.tsx`
- [ ] Playwright E2E tests

---

## Testing Strategy

### Unit Tests

```python
# tests/unit/test_data_scopes.py

def test_scope_hierarchy_validation():
    """Database scope cannot have schema or table name."""
    with pytest.raises(ValidationError):
        DataScope(
            scope_type=ScopeType.DATABASE,
            database_name="analytics",
            schema_name="gold",  # Invalid!
            operations=[ScopeOperation.READ]
        )

def test_scope_permission_resolution():
    """Most specific scope wins."""
    scopes = [
        DataScope(scope_type="database", database_name="analytics", operations=["read"]),
        DataScope(scope_type="table", database_name="analytics",
                  schema_name="gold", table_name="pii", operations=[])
    ]

    # Schema inherits from database
    assert check_access(scopes, "analytics", "gold", "users", "read") == True

    # Table override denies access
    assert check_access(scopes, "analytics", "gold", "pii", "read") == False

def test_rate_limit_sliding_window():
    """Rate limiter uses sliding window."""
    limiter = InMemoryRateLimiter()
    config = RateLimitConfig(requests_per_minute=5)

    # First 5 requests allowed
    for i in range(5):
        allowed, _ = limiter.check("key1", config)
        assert allowed

    # 6th request blocked
    allowed, info = limiter.check("key1", config)
    assert not allowed
    assert info["remaining"] == 0
```

### Integration Tests

```python
# tests/integration/test_scoped_data_access.py

@pytest.fixture
def service_account_with_read_scope(db_session):
    """Create service account with read access to analytics.gold."""
    account = create_service_account(db_session, name="test-reader")
    add_scope(db_session, account.id, DataScopeCreate(
        scope_type=ScopeType.SCHEMA,
        database_name="analytics",
        schema_name="gold",
        operations=[ScopeOperation.READ]
    ))
    return account

def test_query_allowed_table(client, service_account_with_read_scope):
    """Service account can query tables within scope."""
    response = client.post(
        "/query/sql",
        headers={"X-API-Key": service_account_with_read_scope.api_key},
        json={"sql": "SELECT * FROM analytics.gold.users LIMIT 10"}
    )
    assert response.status_code == 200

def test_query_denied_table(client, service_account_with_read_scope):
    """Service account cannot query tables outside scope."""
    response = client.post(
        "/query/sql",
        headers={"X-API-Key": service_account_with_read_scope.api_key},
        json={"sql": "SELECT * FROM analytics.bronze.raw_events"}
    )
    assert response.status_code == 403
    assert "Access denied" in response.json()["detail"]

def test_rate_limit_enforcement(client, service_account):
    """Rate limiting blocks excessive requests."""
    # Set low rate limit
    update_rate_limits(service_account.id, RateLimitConfig(requests_per_minute=3))

    # First 3 requests succeed
    for _ in range(3):
        response = client.get(
            "/health",
            headers={"X-API-Key": service_account.api_key}
        )
        assert response.status_code == 200

    # 4th request blocked
    response = client.get(
        "/health",
        headers={"X-API-Key": service_account.api_key}
    )
    assert response.status_code == 429
    assert "Retry-After" in response.headers
```

### E2E Tests (Playwright)

```typescript
// tests/e2e/service-account-management.spec.ts

test('create service account with scopes', async ({ page }) => {
  await page.goto('/user-management');
  await page.click('[data-testid="service-accounts-tab"]');
  await page.click('[data-testid="create-service-account"]');

  // Fill form
  await page.fill('[name="name"]', 'test-pipeline');
  await page.fill('[name="owner_email"]', 'team@company.com');
  await page.fill('[name="business_purpose"]', 'Testing');

  // Add scope
  await page.click('[data-testid="add-scope"]');
  await page.selectOption('[name="scope_type"]', 'schema');
  await page.selectOption('[name="database_name"]', 'analytics');
  await page.selectOption('[name="schema_name"]', 'gold');
  await page.check('[name="operations-read"]');

  await page.click('[data-testid="save"]');

  // Verify API key displayed
  await expect(page.locator('[data-testid="api-key"]')).toBeVisible();
  await expect(page.locator('[data-testid="key-warning"]')).toContainText('only shown once');
});
```

---

## Rollout Plan

### Feature Flag

```python
# Enable via API
POST /config/v2/flags/service_account_scopes_enabled/toggle

# Or environment variable
FEATURE_SERVICE_ACCOUNT_SCOPES_ENABLED=true
```

### Migration Strategy

1. **Deploy Phase 1** with feature flag disabled
2. Enable flag in **staging** environment
3. Run integration tests against staging
4. Enable flag in **production** (gradual rollout)
5. Monitor metrics and audit logs
6. Enable scope enforcement after validation period

### Backward Compatibility

- **Existing service accounts** continue working with all access
- **New service accounts** created via UI default to no scopes (all access)
- **Scope enforcement** only applies when scopes are explicitly configured
- **Admin notification** when creating service account without scopes

### Monitoring

**Prometheus Metrics:**

```python
# New metrics
catalyst_service_account_requests_total{account_id, endpoint, status}
catalyst_service_account_rate_limited_total{account_id}
catalyst_service_account_scope_denials_total{account_id, database, schema, table}
catalyst_service_account_key_validations_total{status}  # success, invalid, revoked, expired
```

**Grafana Dashboard:**
- Service account request volume by account
- Rate limit hit rate
- Scope denial rate
- Key rotation status
- Failed validation attempts by IP

### Alerts

| Alert | Condition | Severity |
|-------|-----------|----------|
| High scope denial rate | >10 denials/min for account | Warning |
| Brute force attempt | >50 failed validations/min from IP | Critical |
| Key rotation pending | Old key expires in <6 hours | Warning |
| Unusual usage pattern | >3x baseline request volume | Info |

---

## Appendix: SDK Examples

### Python SDK Usage

```python
from catalyst import CatalystClient

# Initialize with API key
client = CatalystClient(
    base_url="http://192.168.1.18:8000",
    api_key="sk_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6_x7"
)

# Query data
result = client.query("SELECT * FROM analytics.gold.user_features LIMIT 100")
df = result.to_pandas()

# Ingest data
client.ingest(
    database="analytics",
    schema="bronze",
    table="raw_events",
    data=events_df,
    mode="append"
)

# Handle rate limiting
try:
    result = client.query("SELECT COUNT(*) FROM analytics.gold.events")
except RateLimitError as e:
    print(f"Rate limited. Retry after {e.retry_after} seconds")
    time.sleep(e.retry_after)
    result = client.query("SELECT COUNT(*) FROM analytics.gold.events")
```

### GitHub Actions Example

```yaml
name: Data Pipeline

on:
  push:
    branches: [main]

jobs:
  ingest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Ingest to Catalyst
        env:
          CATALYST_API_KEY: ${{ secrets.CATALYST_API_KEY }}
        run: |
          curl -X POST "http://catalyst.company.com/ingest/analytics/bronze/events/csv" \
            -H "X-API-Key: $CATALYST_API_KEY" \
            -F "file=@data/events.csv"
```

### LangChain Integration

```python
from langchain.tools import tool
from catalyst import CatalystClient

client = CatalystClient(api_key=os.environ["CATALYST_API_KEY"])

@tool
def query_data(sql: str) -> str:
    """Query the Catalyst data platform using SQL."""
    try:
        result = client.query(sql)
        return result.to_json()
    except ScopeAccessError as e:
        return f"Access denied: {e.message}"
    except RateLimitError as e:
        return f"Rate limited. Retry after {e.retry_after}s"
```

---

## Revision History

| Version | Date | Changes | Author |
|---------|------|---------|--------|
| 1.0 | 2026-01-20 | Initial specification | Architect, Planner, Security Reviewer |
