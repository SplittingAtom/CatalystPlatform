# User-Generated Content (UGC) Storage Architecture

**Status:** Planning
**Target Phase:** Post-module development
**Last Updated:** 2026-01-20

---

## Executive Summary

This document outlines the architecture for storing and securing user-generated content (UGC) in the Catalyst Data Platform, including saved queries, wrangling pipelines, visual query states, and generated code. The recommended approach uses PostgreSQL JSONB for content under 100KB with S3 for larger files, secured by a defense-in-depth model combining API-level authorization with PostgreSQL Row-Level Security (RLS).

---

## Table of Contents

1. [Current State Analysis](#1-current-state-analysis)
2. [Content Types](#2-content-types)
3. [Storage Options Analysis](#3-storage-options-analysis)
4. [Recommended Architecture](#4-recommended-architecture)
5. [Security Model](#5-security-model)
6. [Database Schema](#6-database-schema)
7. [API Design](#7-api-design)
8. [Implementation Roadmap](#8-implementation-roadmap)
9. [Migration Strategy](#9-migration-strategy)
10. [Decision Log](#10-decision-log)

---

## 1. Current State Analysis

### 1.1 Existing UGC Storage

| Content Type | Current Storage | Location | Issues |
|--------------|-----------------|----------|--------|
| BI Dashboards | PostgreSQL JSONB | `bi_dashboards` table | Anonymous session IDs, no user linkage |
| BI Charts | PostgreSQL JSONB | `bi_charts` table | Tied to dashboard ownership |
| Saved Queries | Browser localStorage | `catalyst-saved-queries` | Lost on device change, no sync |
| Query History | Browser localStorage | `catalyst-query-history` | Client-only, max 100 items |
| Visual Query State | React state (memory) | Not persisted | Session only |
| Wrangling Sessions | In-memory Python | `SessionManager` class | 30-minute TTL, no persistence |
| Generated Polars Code | Not stored | Generated on-demand | Ephemeral |
| App Config | PostgreSQL JSONB | `app_config` table | Working well, versioned |

### 1.2 Identified Gaps

| Gap | Impact | Priority |
|-----|--------|----------|
| Saved queries not synced | Lost on browser/device change | High |
| Visual query state ephemeral | Cannot save/share complex joins | High |
| Wrangling pipelines not persisted | Repeated work, no automation | High |
| BI dashboards use anonymous IDs | No true user ownership | Medium |
| No sharing mechanism | Single-user only | Medium |
| localStorage size limits (~5MB) | Data loss at scale | Low |
| No notebook storage | Future feature blocked | Low |

---

## 2. Content Types

### 2.1 JSON Content

| Type | Typical Size | Versioning Need | Search Need |
|------|--------------|-----------------|-------------|
| Saved queries (SQL + visual state) | 1-50 KB | Yes (history) | Full-text on SQL |
| Dashboard configurations | 5-100 KB | Yes (rollback) | Name, description |
| Chart definitions | 1-20 KB | Via dashboard | Name |
| Wrangling pipelines | 5-100 KB | Yes | Source table, operations |
| Visual query builder state | 10-50 KB | Via saved query | Tables, joins |

### 2.2 Code Content

| Type | Typical Size | Execution Risk | Storage Need |
|------|--------------|----------------|--------------|
| Generated Polars code | 1-10 KB | Display only | Optional |
| SQL queries in charts | 0.5-5 KB | Validated execution | Required |
| Custom ETL scripts (future) | 1-50 KB | Sandboxed execution | Required |
| Notebook cells (future) | Variable | Sandboxed execution | S3 |

---

## 3. Storage Options Analysis

### 3.1 Option A: PostgreSQL JSONB (Recommended for most UGC)

```
┌─────────────┐     ┌──────────────────────────────────────────┐
│   Frontend  │────▶│  PostgreSQL                              │
│   (React)   │     │  ┌────────────────────────────────────┐  │
└─────────────┘     │  │  saved_queries                     │  │
                    │  │  - id UUID                         │  │
                    │  │  - owner_user_id UUID (FK)         │  │
                    │  │  - sql TEXT                        │  │
                    │  │  - visual_state JSONB              │  │
                    │  │  - visibility visibility_level     │  │
                    │  └────────────────────────────────────┘  │
                    └──────────────────────────────────────────┘
```

**Pros:**
- Already proven with BI dashboards
- ACID transactions for consistency
- Rich querying with JSONB operators (`@>`, `?`, `->`)
- GIN indexes for fast JSON path queries
- Native versioning pattern established
- Single backup/restore strategy
- Integrated with existing auth/permissions

**Cons:**
- Not optimized for very large documents (>1MB)
- No real-time collaboration primitives
- Version history grows table size

**Best For:** Saved queries, visual query state, dashboard configs, wrangling pipelines

### 3.2 Option B: S3 + PostgreSQL Index (For large files)

```
┌─────────────┐     ┌───────────────────────┐     ┌───────────────────────┐
│   Frontend  │────▶│  PostgreSQL (Index)   │────▶│  MinIO S3             │
│   (React)   │     │  - id, name, tags     │     │  /ugc/{user}/{type}/  │
└─────────────┘     │  - s3_path VARCHAR    │     │    {id}.json          │
                    │  - size_bytes         │     │    {id}.ipynb         │
                    └───────────────────────┘     └───────────────────────┘
```

**Pros:**
- Unlimited storage capacity
- Cost-effective for large files
- Native versioning via S3 object versioning
- Existing MinIO infrastructure

**Cons:**
- Two-phase reads (index + content)
- No transactional consistency across DB and S3
- Higher latency for small objects

**Best For:** Notebooks (>1MB), large exports, archived pipelines

### 3.3 Option C: MongoDB (Not Recommended)

**Why Not:**
- New infrastructure overhead
- Splits data across two databases
- Overkill for current scale (<10K documents)
- No ACID transactions across PostgreSQL and MongoDB

### 3.4 Option D: Git-Based Storage (Not Recommended for Primary)

**Why Not:**
- Complex API for non-developers
- Poor for frequent small updates
- Merge conflicts require resolution logic

**Potential Future Use:** Production pipeline versioning, CI/CD integration

---

## 4. Recommended Architecture

### 4.1 Hybrid Approach

```
┌─────────────────────────────────────────────────────────────────────────┐
│                              DATA FLOW                                   │
└─────────────────────────────────────────────────────────────────────────┘

                         ┌─────────────────────┐
                         │   Content Type      │
                         │   Classification    │
                         └──────────┬──────────┘
                                    │
         ┌──────────────────────────┼──────────────────────────┐
         │                          │                          │
         ▼                          ▼                          ▼
┌─────────────────┐      ┌─────────────────┐      ┌─────────────────┐
│   Small JSON    │      │  Large Files    │      │  Code/Scripts   │
│   (<100KB)      │      │  (>100KB)       │      │                 │
│                 │      │                 │      │                 │
│ • Saved queries │      │ • Notebooks     │      │ • Polars code   │
│ • Visual state  │      │ • Large exports │      │ • Custom ETL    │
│ • Dashboard cfg │      │                 │      │                 │
│ • Wrangling ops │      │                 │      │                 │
└────────┬────────┘      └────────┬────────┘      └────────┬────────┘
         │                        │                        │
         ▼                        ▼                        ▼
┌─────────────────┐      ┌─────────────────┐      ┌─────────────────┐
│   PostgreSQL    │      │   MinIO S3      │      │   PostgreSQL    │
│   JSONB         │      │   + PG Index    │      │   TEXT          │
└─────────────────┘      └─────────────────┘      └─────────────────┘
```

### 4.2 Storage Decision Matrix

| Content Type | Primary Storage | Versioning | Search |
|--------------|-----------------|------------|--------|
| Saved Queries | PostgreSQL JSONB | Table-level snapshots | Full-text on SQL |
| Visual Query State | PostgreSQL JSONB | Via saved query | JSONB path queries |
| Wrangling Pipelines | PostgreSQL JSONB | Table-level snapshots | Full-text |
| Generated Code | PostgreSQL TEXT | Table-level | Full-text |
| Dashboard Configs | PostgreSQL JSONB (existing) | Table-level | Full-text |
| Notebooks (future) | S3 + PostgreSQL index | S3 versioning | PostgreSQL FTS |

---

## 5. Security Model

### 5.1 Ownership Model

Every piece of UGC is tied to a user with configurable visibility:

```sql
CREATE TYPE visibility_level AS ENUM (
    'private',      -- Only owner can access
    'team',         -- Owner's groups can access
    'organization', -- All authenticated users
    'public'        -- Anyone with link (feature flag controlled)
);
```

### 5.2 Defense in Depth

```
┌─────────────────────────────────────────────────────────────────┐
│                        SECURITY LAYERS                          │
└─────────────────────────────────────────────────────────────────┘

  Request ──▶ ┌──────────────────────┐
              │  Layer 1: API        │
              │  Authorization       │  ◀── User-friendly errors
              │  (FastAPI middleware)│      Quick rejection
              └──────────┬───────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │  Layer 2: PostgreSQL │
              │  Row-Level Security  │  ◀── Database-enforced
              │  (RLS policies)      │      Backstop protection
              └──────────┬───────────┘
                         │
                         ▼
              ┌──────────────────────┐
              │  Layer 3: Audit Log  │
              │  (All access logged) │  ◀── Forensics & compliance
              └──────────────────────┘
```

### 5.3 Access Resolution Flow

```
                           │
            ┌──────────────┴──────────────┐
            ▼                             │
     ┌─────────────┐                      │
     │ Super Admin │───── YES ───▶ ALLOW  │
     └─────────────┘                      │
            │ NO                          │
            ▼                             │
     ┌─────────────┐                      │
     │   Owner?    │───── YES ───▶ ALLOW  │
     └─────────────┘                      │
            │ NO                          │
            ▼                             │
     ┌─────────────┐                      │
     │  Explicit   │───── YES ───▶ CHECK  │
     │   Share?    │              ACCESS  │
     └─────────────┘              LEVEL   │
            │ NO                          │
            ▼                             │
     ┌─────────────┐                      │
     │ Visibility  │──▶ Check level       │
     │   Check     │    (team/org/public) │
     └─────────────┘                      │
            │ NO MATCH                    │
            ▼                             │
         DENY ◀───────────────────────────┘
```

### 5.4 Permission Levels

| Level | Capabilities |
|-------|--------------|
| `view` | Read content, execute queries |
| `edit` | Modify content, change settings |
| `admin` | Delete content, manage shares |

### 5.5 SQL Query Validation

All stored SQL queries are validated before storage and execution:

**Blocked Patterns (Rejected):**
- `DROP`, `TRUNCATE`, `ALTER` statements
- `EXEC`, `CALL` (stored procedures)
- `INTO OUTFILE`, `LOAD_FILE` (file operations)
- SQL injection patterns (`;--`, `UNION SELECT...users`)
- `GRANT`, `REVOKE` (privilege changes)

**Warning Patterns (Allowed but flagged):**
- `DELETE`, `UPDATE`, `INSERT` (require review)
- Very high `LIMIT` values (>10,000)
- Subqueries (elevated risk level)

**Risk Levels:**
| Level | Meaning |
|-------|---------|
| `safe` | SELECT only, no subqueries |
| `medium` | SELECT with subqueries, CTEs |
| `high` | DML (INSERT/UPDATE/DELETE) |
| `blocked` | Dangerous operations |

### 5.6 Code Execution Security

| Content | Execution Model | Risk Mitigation |
|---------|-----------------|-----------------|
| SQL in charts | Executed via DuckDB | Validated, table references checked |
| Generated Polars code | **Display only**, never `exec()` | User downloads and runs locally |
| Wrangling operations | Whitelist of allowed ops | `ALLOWED_OPERATIONS` enum |
| Notebooks (future) | Sandboxed kernel | Resource limits, network isolation |

### 5.7 Audit Logging

Every UGC access attempt is logged:

| Field | Purpose |
|-------|---------|
| `content_type` | dashboard, query, pipeline |
| `content_id` | UUID of content |
| `event_type` | created, viewed, executed, edited, deleted, shared, access_denied |
| `user_id` | Acting user |
| `ip_address` | Request origin |
| `user_agent` | Client info |
| `details` | Additional context (JSONB) |

---

## 6. Database Schema

### 6.1 New Tables

```sql
-- Visibility levels for UGC
CREATE TYPE visibility_level AS ENUM (
    'private', 'team', 'organization', 'public'
);

-- Share permission levels
CREATE TYPE share_access AS ENUM ('view', 'edit', 'admin');

-- ============================================
-- SAVED QUERIES
-- ============================================
CREATE TABLE saved_queries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    folder VARCHAR(100),

    -- Content
    sql_text TEXT NOT NULL,
    sql_hash VARCHAR(64) GENERATED ALWAYS AS (encode(sha256(sql_text::bytea), 'hex')) STORED,
    visual_state JSONB,  -- VisualQueryState from visual builder

    -- Ownership & Security
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility visibility_level NOT NULL DEFAULT 'private',

    -- Validation
    is_validated BOOLEAN DEFAULT FALSE,
    risk_level VARCHAR(20),  -- safe, medium, high
    validated_at TIMESTAMPTZ,

    -- Metadata
    tags TEXT[] DEFAULT '{}',
    last_executed_at TIMESTAMPTZ,
    execution_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================
-- SAVED QUERY VERSIONS
-- ============================================
CREATE TABLE saved_query_versions (
    id SERIAL PRIMARY KEY,
    query_id UUID NOT NULL REFERENCES saved_queries(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    sql_text TEXT NOT NULL,
    visual_state JSONB,
    change_type VARCHAR(20) NOT NULL,  -- create, update, restore
    changed_by UUID REFERENCES users(id),
    changed_at TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE(query_id, version)
);

-- ============================================
-- WRANGLING PIPELINES
-- ============================================
CREATE TABLE wrangling_pipelines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,

    -- Pipeline definition
    source_table VARCHAR(500),
    operations JSONB NOT NULL,  -- Array of WranglingOperation
    generated_code TEXT,

    -- Ownership & Security
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility visibility_level NOT NULL DEFAULT 'private',

    -- Validation
    is_validated BOOLEAN DEFAULT FALSE,
    validated_at TIMESTAMPTZ,

    -- Metadata
    is_template BOOLEAN DEFAULT FALSE,
    last_executed_at TIMESTAMPTZ,
    execution_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================
-- CONTENT SHARES
-- ============================================
CREATE TABLE content_shares (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Content reference (polymorphic)
    content_type VARCHAR(50) NOT NULL,  -- 'dashboard', 'query', 'pipeline'
    content_id UUID NOT NULL,

    -- Share target (exactly one must be set)
    shared_with_user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    shared_with_group_id UUID REFERENCES groups(id) ON DELETE CASCADE,
    shared_with_role_id UUID REFERENCES roles(id) ON DELETE CASCADE,

    -- Access level
    access share_access NOT NULL DEFAULT 'view',

    -- Metadata
    shared_by UUID NOT NULL REFERENCES users(id),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT single_share_target CHECK (
        (shared_with_user_id IS NOT NULL)::int +
        (shared_with_group_id IS NOT NULL)::int +
        (shared_with_role_id IS NOT NULL)::int = 1
    )
);

-- ============================================
-- UGC AUDIT LOG
-- ============================================
CREATE TABLE ugc_audit_log (
    id BIGSERIAL PRIMARY KEY,
    content_type VARCHAR(50) NOT NULL,
    content_id UUID NOT NULL,
    event_type VARCHAR(50) NOT NULL,
    user_id UUID REFERENCES users(id),
    service_account_id UUID REFERENCES service_accounts(id),
    session_id VARCHAR(255),
    ip_address INET,
    user_agent TEXT,
    details JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================
-- INDEXES
-- ============================================
CREATE INDEX idx_saved_queries_owner ON saved_queries(owner_user_id);
CREATE INDEX idx_saved_queries_visibility ON saved_queries(visibility);
CREATE INDEX idx_saved_queries_folder ON saved_queries(owner_user_id, folder);
CREATE INDEX idx_saved_queries_tags ON saved_queries USING GIN(tags);

CREATE INDEX idx_wrangling_pipelines_owner ON wrangling_pipelines(owner_user_id);
CREATE INDEX idx_wrangling_pipelines_source ON wrangling_pipelines(source_table);

CREATE INDEX idx_content_shares_content ON content_shares(content_type, content_id);
CREATE INDEX idx_content_shares_user ON content_shares(shared_with_user_id);
CREATE INDEX idx_content_shares_group ON content_shares(shared_with_group_id);

CREATE INDEX idx_ugc_audit_content ON ugc_audit_log(content_type, content_id, created_at DESC);
CREATE INDEX idx_ugc_audit_user ON ugc_audit_log(user_id, created_at DESC);
```

### 6.2 Row-Level Security Policies

```sql
-- Enable RLS
ALTER TABLE saved_queries ENABLE ROW LEVEL SECURITY;
ALTER TABLE wrangling_pipelines ENABLE ROW LEVEL SECURITY;
ALTER TABLE content_shares ENABLE ROW LEVEL SECURITY;

-- Helper function to get current user from session
CREATE OR REPLACE FUNCTION current_app_user_id()
RETURNS UUID AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_user_id', TRUE), '')::UUID;
END;
$$ LANGUAGE plpgsql STABLE;

-- Access check function (see full implementation in security section)
CREATE OR REPLACE FUNCTION can_access_content(
    p_content_type VARCHAR,
    p_content_id UUID,
    p_owner_user_id UUID,
    p_visibility visibility_level,
    p_required_access share_access DEFAULT 'view'
) RETURNS BOOLEAN AS $$
-- Implementation checks: super_admin, owner, shares, visibility
$$ LANGUAGE plpgsql STABLE SECURITY DEFINER;

-- Example policy for saved_queries
CREATE POLICY saved_queries_select ON saved_queries
    FOR SELECT USING (
        can_access_content('query', id, owner_user_id, visibility, 'view')
    );

CREATE POLICY saved_queries_insert ON saved_queries
    FOR INSERT WITH CHECK (owner_user_id = current_app_user_id());

CREATE POLICY saved_queries_update ON saved_queries
    FOR UPDATE USING (
        can_access_content('query', id, owner_user_id, visibility, 'edit')
    );

CREATE POLICY saved_queries_delete ON saved_queries
    FOR DELETE USING (
        owner_user_id = current_app_user_id()
        OR can_access_content('query', id, owner_user_id, visibility, 'admin')
    );
```

### 6.3 Updates to Existing Tables

```sql
-- Add proper user linkage to bi_dashboards
ALTER TABLE bi_dashboards
    ADD COLUMN owner_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN visibility visibility_level NOT NULL DEFAULT 'private',
    ADD COLUMN created_by_session VARCHAR(255);

-- Migrate existing anonymous data
UPDATE bi_dashboards
SET created_by_session = owner_id
WHERE owner_id LIKE 'anon:%';
```

---

## 7. API Design

### 7.1 Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| **Saved Queries** | | |
| GET | `/ugc/queries` | List user's saved queries |
| POST | `/ugc/queries` | Create saved query |
| GET | `/ugc/queries/{id}` | Get saved query |
| PUT | `/ugc/queries/{id}` | Update saved query |
| DELETE | `/ugc/queries/{id}` | Delete saved query |
| GET | `/ugc/queries/{id}/versions` | Get version history |
| POST | `/ugc/queries/{id}/versions/{v}/restore` | Restore version |
| POST | `/ugc/queries/{id}/execute` | Execute query |
| **Wrangling Pipelines** | | |
| GET | `/ugc/pipelines` | List user's pipelines |
| POST | `/ugc/pipelines` | Create pipeline |
| GET | `/ugc/pipelines/{id}` | Get pipeline |
| PUT | `/ugc/pipelines/{id}` | Update pipeline |
| DELETE | `/ugc/pipelines/{id}` | Delete pipeline |
| POST | `/ugc/pipelines/{id}/execute` | Execute pipeline |
| POST | `/ugc/pipelines/{id}/code` | Generate code |
| **Sharing** | | |
| GET | `/ugc/{type}/{id}/shares` | List shares |
| POST | `/ugc/{type}/{id}/shares` | Create share |
| DELETE | `/ugc/shares/{share_id}` | Remove share |
| POST | `/ugc/{type}/{id}/share-link` | Generate share link |
| **Search** | | |
| GET | `/ugc/search?q={query}` | Search across all UGC |

### 7.2 Request/Response Models

```python
# Saved Query
class SavedQueryCreate(BaseModel):
    name: str
    description: Optional[str] = None
    folder: Optional[str] = None
    sql_text: str
    visual_state: Optional[dict] = None
    tags: list[str] = []
    visibility: str = "private"

class SavedQueryResponse(BaseModel):
    id: UUID
    name: str
    description: Optional[str]
    folder: Optional[str]
    sql_text: str
    visual_state: Optional[dict]
    tags: list[str]
    visibility: str
    owner_user_id: UUID
    is_validated: bool
    risk_level: Optional[str]
    execution_count: int
    created_at: datetime
    updated_at: datetime

# Sharing
class ShareCreate(BaseModel):
    shared_with_user_id: Optional[UUID] = None
    shared_with_group_id: Optional[UUID] = None
    access: str = "view"  # view, edit, admin
    expires_at: Optional[datetime] = None
```

---

## 8. Implementation Roadmap

### Phase 1: Foundation (Week 1-2)

| Task | Priority | Dependencies |
|------|----------|--------------|
| Create database migration script | High | None |
| Implement `saved_queries` table | High | Migration |
| Implement `wrangling_pipelines` table | High | Migration |
| Implement `content_shares` table | High | Migration |
| Create UGC audit log table | Medium | Migration |

### Phase 2: API Layer (Week 2-3)

| Task | Priority | Dependencies |
|------|----------|--------------|
| Create `api/routes/ugc.py` | High | Phase 1 |
| Implement authorization middleware | High | Phase 1 |
| Add query validation service | High | Phase 1 |
| Implement version history endpoints | Medium | UGC routes |
| Add sharing endpoints | Medium | UGC routes |

### Phase 3: Security (Week 3-4)

| Task | Priority | Dependencies |
|------|----------|--------------|
| Enable RLS on UGC tables | High | Phase 1 |
| Create RLS helper functions | High | Phase 1 |
| Create RLS policies | High | Helper functions |
| Implement audit logging | Medium | UGC routes |
| Add share token generation | Medium | Sharing endpoints |

### Phase 4: Frontend Migration (Week 4-5)

| Task | Priority | Dependencies |
|------|----------|--------------|
| Update `saved-queries.tsx` to use API | High | Phase 2 |
| Add localStorage migration prompt | Medium | API integration |
| Update visual query builder state persistence | High | Phase 2 |
| Add wrangling pipeline save UI | Medium | Phase 2 |
| Implement sharing UI | Medium | Sharing endpoints |

### Phase 5: Testing & Validation (Week 5-6)

| Task | Priority | Dependencies |
|------|----------|--------------|
| Unit tests for authorization | High | Phase 2-3 |
| Integration tests for RLS | High | Phase 3 |
| Security penetration testing | High | All phases |
| Performance testing | Medium | All phases |
| Migration dry run | High | Phase 4 |

---

## 9. Migration Strategy

### 9.1 localStorage to PostgreSQL

1. **Detection**: On app load, check for localStorage data
2. **Prompt**: Show migration dialog to authenticated users
3. **Transfer**: POST localStorage content to `/ugc/migrate` endpoint
4. **Verify**: Confirm data appears in UI from server
5. **Cleanup**: Clear localStorage after successful migration
6. **Fallback**: Keep localStorage as read-only backup for 30 days

### 9.2 Anonymous BI Dashboards

1. **Add columns**: `owner_user_id`, `visibility`, `created_by_session`
2. **Preserve sessions**: Copy `owner_id` to `created_by_session`
3. **Claim flow**: Authenticated users can claim dashboards matching their session
4. **Orphan handling**: Dashboards unclaimed after 90 days marked for deletion

### 9.3 Rollback Plan

1. Keep localStorage code paths (disabled by feature flag)
2. Database migration includes down migration
3. API versioning allows old clients to work
4. Audit log enables data recovery if needed

---

## 10. Decision Log

### ADR-001: PostgreSQL JSONB for UGC Storage

**Date:** 2026-01-20
**Status:** Accepted

**Context:** Need to store user-generated content including saved queries, wrangling pipelines, and visual query states.

**Decision:** Use PostgreSQL JSONB as the primary storage for UGC under 100KB, with S3 for larger files.

**Consequences:**
- (+) Unified backup strategy
- (+) ACID transactions
- (+) Existing patterns from BI module
- (+) Rich querying capabilities
- (-) Not optimized for real-time collaboration
- (-) Version history increases table size

### ADR-002: Defense in Depth Security Model

**Date:** 2026-01-20
**Status:** Accepted

**Context:** UGC contains potentially sensitive data (queries, pipelines) that must be protected per-user.

**Decision:** Implement two-layer security: API-level authorization + PostgreSQL Row-Level Security.

**Consequences:**
- (+) No single bypass vector
- (+) Database-enforced as backstop
- (+) User-friendly errors from API
- (-) More complex implementation
- (-) Must keep authorization logic in sync

### ADR-003: SQL Validation Before Storage

**Date:** 2026-01-20
**Status:** Accepted

**Context:** Stored SQL queries could contain dangerous operations (DROP, DELETE, injection).

**Decision:** Validate all SQL queries before storage, blocking dangerous patterns and flagging risky ones.

**Consequences:**
- (+) Prevents accidental/malicious data destruction
- (+) Risk classification enables review workflows
- (-) May block legitimate advanced queries
- (-) Validation logic must be maintained

---

## Appendix A: File Locations

| Component | Location |
|-----------|----------|
| Database migration | `docker/postgres/init/05-ugc-schema.sql` |
| UGC API routes | `api/routes/ugc.py` |
| Authorization helpers | `core/ugc_authorization.py` |
| Query validator | `core/query_validator.py` |
| Audit logger | `core/ugc_audit.py` |
| Sharing service | `core/sharing.py` |
| Frontend saved queries | `ui/src/components/query/saved-queries.tsx` |
| Frontend API client | `ui/src/lib/ugc-api.ts` |

## Appendix B: Related Documentation

- [Configuration Management](configuration.md)
- [Authentication](../CLAUDE.md#authentication)
- [BI Module Schema](../docker/postgres/init/03-bi-schema.sql)
- [Auth Schema](../docker/postgres/init/04-auth-schema.sql)

---

*This document will be updated as implementation progresses.*
