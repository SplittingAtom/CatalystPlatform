# SAML 2.0 SSO Database Migration Specification

**Status:** Proposed
**Date:** 2026-02-12
**Parent Spec:** [SAML SSO Technical Specification](./saml-sso-spec.md)
**Migration File:** `docker/supabase/migrations/add_sso_tables.sql`

---

## 1. Overview

This document specifies the database schema changes required to support SAML 2.0 SSO in Catalyst. The migration creates two new tables (`sso_providers`, `sso_group_mappings`), adds new audit event types, and inserts the `sso_enabled` feature flag.

**Target Database:** Supabase App DB (port 5433)
**Schema:** `public`
**Depends On:** `01-catalyst-app-schema.sql` (base schema), `04-gbac-migration.sql` (GBAC columns)

---

## 2. New Tables

### 2.1 `sso_providers`

Stores SSO provider configuration. Each row represents a SAML IdP registered in both GoTrue and Catalyst.

```sql
CREATE TABLE IF NOT EXISTS sso_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gotrue_provider_id UUID NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    domain VARCHAR(255) NOT NULL UNIQUE,
    metadata_url TEXT,
    metadata_xml TEXT,
    entity_id VARCHAR(500),
    group_claim_attribute VARCHAR(255) DEFAULT 'groups',
    auto_create_groups BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_provider_name CHECK (char_length(name) >= 2 AND char_length(name) <= 255),
    CONSTRAINT valid_domain CHECK (
        domain ~ '^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.[a-zA-Z]{2,}$'
    ),
    CONSTRAINT metadata_provided CHECK (metadata_url IS NOT NULL OR metadata_xml IS NOT NULL)
);
```

**Column Details:**

| Column | Type | Nullable | Default | Description |
|--------|------|----------|---------|-------------|
| `id` | UUID | No | `gen_random_uuid()` | Catalyst-internal provider ID |
| `gotrue_provider_id` | UUID | No | - | ID from GoTrue's `saml_providers` table. Used to proxy admin API calls. |
| `name` | VARCHAR(255) | No | - | Human-readable display name (e.g., "Acme Corp SSO") |
| `domain` | VARCHAR(255) | No | - | Email domain for SSO routing (e.g., "acme.com"). One domain per provider. |
| `metadata_url` | TEXT | Yes | - | URL to IdP SAML metadata XML. Used for auto-refresh of certificates. |
| `metadata_xml` | TEXT | Yes | - | Raw IdP SAML metadata XML. Used when URL is not available. |
| `entity_id` | VARCHAR(500) | Yes | - | IdP Entity ID extracted from metadata. Stored for display purposes. |
| `group_claim_attribute` | VARCHAR(255) | Yes | `'groups'` | Name of the SAML attribute containing group membership. |
| `auto_create_groups` | BOOLEAN | No | `FALSE` | When true, unmapped IdP group names auto-create Catalyst groups. |
| `is_active` | BOOLEAN | No | `TRUE` | When false, SSO login is disabled for this provider's domain. |
| `created_by` | UUID | Yes | - | Admin who created this provider. FK to `users.id`. |
| `created_at` | TIMESTAMPTZ | No | `NOW()` | Creation timestamp |
| `updated_at` | TIMESTAMPTZ | No | `NOW()` | Last update timestamp (auto-updated by trigger) |

### 2.2 `sso_group_mappings`

Maps IdP group names from SAML assertions to Catalyst GBAC groups.

```sql
CREATE TABLE IF NOT EXISTS sso_group_mappings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES sso_providers(id) ON DELETE CASCADE,
    idp_group_name VARCHAR(255) NOT NULL,
    catalyst_group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_provider_idp_group UNIQUE (provider_id, idp_group_name),
    CONSTRAINT valid_idp_group_name CHECK (char_length(idp_group_name) >= 1 AND char_length(idp_group_name) <= 255)
);
```

**Column Details:**

| Column | Type | Nullable | Default | Description |
|--------|------|----------|---------|-------------|
| `id` | UUID | No | `gen_random_uuid()` | Mapping ID |
| `provider_id` | UUID | No | - | FK to `sso_providers.id`. Cascading delete removes mappings when provider is deleted. |
| `idp_group_name` | VARCHAR(255) | No | - | Group name as it appears in the SAML assertion (case-sensitive). |
| `catalyst_group_id` | UUID | No | - | FK to `groups.id`. Cascading delete removes mapping when Catalyst group is deleted. |
| `created_at` | TIMESTAMPTZ | No | `NOW()` | Creation timestamp |
| `updated_at` | TIMESTAMPTZ | No | `NOW()` | Last update timestamp |

**Unique Constraint:** `(provider_id, idp_group_name)` ensures each IdP group name is mapped to exactly one Catalyst group per provider. A Catalyst group can be the target of multiple mappings (from different IdP groups or providers).

---

## 3. Indexes

```sql
-- sso_providers
CREATE INDEX IF NOT EXISTS idx_sso_providers_domain ON sso_providers(domain);
CREATE INDEX IF NOT EXISTS idx_sso_providers_gotrue_id ON sso_providers(gotrue_provider_id);
CREATE INDEX IF NOT EXISTS idx_sso_providers_active ON sso_providers(is_active) WHERE is_active = TRUE;

-- sso_group_mappings
CREATE INDEX IF NOT EXISTS idx_sso_group_mappings_provider ON sso_group_mappings(provider_id);
CREATE INDEX IF NOT EXISTS idx_sso_group_mappings_group ON sso_group_mappings(catalyst_group_id);
```

---

## 4. Triggers

Reuses the existing `update_updated_at_column()` trigger function defined in `01-catalyst-app-schema.sql`.

```sql
DROP TRIGGER IF EXISTS trigger_sso_providers_updated_at ON sso_providers;
CREATE TRIGGER trigger_sso_providers_updated_at
    BEFORE UPDATE ON sso_providers
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS trigger_sso_group_mappings_updated_at ON sso_group_mappings;
CREATE TRIGGER trigger_sso_group_mappings_updated_at
    BEFORE UPDATE ON sso_group_mappings
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();
```

---

## 5. Audit Event Types

New values added to the `audit_event_type` enum. PostgreSQL requires `ALTER TYPE ... ADD VALUE` to run outside of a transaction block, so each statement is wrapped individually.

```sql
DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_login';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_created';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_updated';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_deleted';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_group_sync';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_connection_test';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
```

**Note:** `ALTER TYPE ... ADD VALUE` cannot be rolled back within a transaction. The `IF NOT EXISTS` clause (available in PostgreSQL 12+) prevents errors on re-run.

---

## 6. Feature Flag

```sql
INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('sso_enabled', FALSE, 'Enable SAML 2.0 Single Sign-On (SSO) authentication')
ON CONFLICT (flag_key) DO NOTHING;
```

---

## 7. Existing Table Changes

**None required.** The following columns already exist from the GBAC migration (`docker/supabase/init/04-gbac-migration.sql`):

| Table | Column | Purpose for SSO |
|-------|--------|-----------------|
| `users` | `idp_id` | SAML NameID |
| `users` | `idp_source` | Provider name (e.g., "okta") |
| `groups` | `idp_id` | IdP group name |
| `groups` | `idp_source` | Provider name |
| `groups` | `is_idp_managed` | `true` for SSO-managed groups |

Existing indexes on these columns (`idx_groups_idp_id`, `idx_groups_idp_managed`, `idx_users_idp_id`) are also already in place.

---

## 8. Table Comments

```sql
COMMENT ON TABLE sso_providers IS 'SAML 2.0 SSO identity provider configurations. Each provider maps to one email domain.';
COMMENT ON TABLE sso_group_mappings IS 'Maps IdP group names from SAML assertions to Catalyst GBAC groups.';

COMMENT ON COLUMN sso_providers.gotrue_provider_id IS 'ID of the provider in GoTrue''s saml_providers table. Used for admin API calls.';
COMMENT ON COLUMN sso_providers.domain IS 'Email domain for SSO routing. Users with this domain see the SSO login option.';
COMMENT ON COLUMN sso_providers.metadata_url IS 'URL to IdP SAML metadata XML. Fetched on provider creation and updates.';
COMMENT ON COLUMN sso_providers.group_claim_attribute IS 'SAML assertion attribute name containing group membership list.';
COMMENT ON COLUMN sso_providers.auto_create_groups IS 'When true, IdP groups without a mapping auto-create a new Catalyst group.';

COMMENT ON COLUMN sso_group_mappings.idp_group_name IS 'Group name as it appears in the SAML assertion (case-sensitive match).';
COMMENT ON COLUMN sso_group_mappings.catalyst_group_id IS 'Target Catalyst GBAC group. User is added to this group when IdP group is in the claim.';
```

---

## 9. Complete Migration Script

The complete migration file ready to be placed at `docker/supabase/migrations/add_sso_tables.sql`:

```sql
-- ============================================================================
-- SSO Migration: SAML 2.0 Single Sign-On Support
-- ============================================================================
-- Creates sso_providers and sso_group_mappings tables, adds SSO audit event
-- types, and inserts the sso_enabled feature flag.
--
-- Run after: 01-catalyst-app-schema.sql, 04-gbac-migration.sql
-- Target: Supabase App DB (port 5433)
-- ============================================================================

SET search_path TO public;

-- ============================================================================
-- NEW AUDIT EVENT TYPES
-- ============================================================================

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_login';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_created';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_updated';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_provider_deleted';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_group_sync';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'sso_connection_test';
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- ============================================================================
-- SSO PROVIDERS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS sso_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gotrue_provider_id UUID NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    domain VARCHAR(255) NOT NULL UNIQUE,
    metadata_url TEXT,
    metadata_xml TEXT,
    entity_id VARCHAR(500),
    group_claim_attribute VARCHAR(255) DEFAULT 'groups',
    auto_create_groups BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_provider_name CHECK (char_length(name) >= 2 AND char_length(name) <= 255),
    CONSTRAINT valid_domain CHECK (
        domain ~ '^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.[a-zA-Z]{2,}$'
    ),
    CONSTRAINT metadata_provided CHECK (metadata_url IS NOT NULL OR metadata_xml IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_sso_providers_domain ON sso_providers(domain);
CREATE INDEX IF NOT EXISTS idx_sso_providers_gotrue_id ON sso_providers(gotrue_provider_id);
CREATE INDEX IF NOT EXISTS idx_sso_providers_active ON sso_providers(is_active) WHERE is_active = TRUE;

DROP TRIGGER IF EXISTS trigger_sso_providers_updated_at ON sso_providers;
CREATE TRIGGER trigger_sso_providers_updated_at
    BEFORE UPDATE ON sso_providers
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- SSO GROUP MAPPINGS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS sso_group_mappings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID NOT NULL REFERENCES sso_providers(id) ON DELETE CASCADE,
    idp_group_name VARCHAR(255) NOT NULL,
    catalyst_group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_provider_idp_group UNIQUE (provider_id, idp_group_name),
    CONSTRAINT valid_idp_group_name CHECK (char_length(idp_group_name) >= 1 AND char_length(idp_group_name) <= 255)
);

CREATE INDEX IF NOT EXISTS idx_sso_group_mappings_provider ON sso_group_mappings(provider_id);
CREATE INDEX IF NOT EXISTS idx_sso_group_mappings_group ON sso_group_mappings(catalyst_group_id);

DROP TRIGGER IF EXISTS trigger_sso_group_mappings_updated_at ON sso_group_mappings;
CREATE TRIGGER trigger_sso_group_mappings_updated_at
    BEFORE UPDATE ON sso_group_mappings
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('sso_enabled', FALSE, 'Enable SAML 2.0 Single Sign-On (SSO) authentication')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- TABLE COMMENTS
-- ============================================================================

COMMENT ON TABLE sso_providers IS 'SAML 2.0 SSO identity provider configurations. Each provider maps to one email domain.';
COMMENT ON TABLE sso_group_mappings IS 'Maps IdP group names from SAML assertions to Catalyst GBAC groups.';

COMMENT ON COLUMN sso_providers.gotrue_provider_id IS 'ID of the provider in GoTrue''s saml_providers table. Used for admin API calls.';
COMMENT ON COLUMN sso_providers.domain IS 'Email domain for SSO routing. Users with this domain see the SSO login option.';
COMMENT ON COLUMN sso_providers.metadata_url IS 'URL to IdP SAML metadata XML. Fetched on provider creation and updates.';
COMMENT ON COLUMN sso_providers.group_claim_attribute IS 'SAML assertion attribute name containing group membership list.';
COMMENT ON COLUMN sso_providers.auto_create_groups IS 'When true, IdP groups without a mapping auto-create a new Catalyst group.';
COMMENT ON COLUMN sso_group_mappings.idp_group_name IS 'Group name as it appears in the SAML assertion (case-sensitive match).';
COMMENT ON COLUMN sso_group_mappings.catalyst_group_id IS 'Target Catalyst GBAC group. User is added to this group when IdP group is in the claim.';
```

---

## 10. Rollback Script

To reverse the migration, run the following SQL. Note that `ALTER TYPE ... DROP VALUE` is not supported in PostgreSQL, so the audit event type values cannot be removed (they will remain in the enum but are harmless if unused).

```sql
-- ============================================================================
-- SSO Migration Rollback
-- WARNING: This drops all SSO configuration data permanently.
-- ============================================================================

SET search_path TO public;

-- Drop tables (cascading deletes handle foreign keys)
DROP TABLE IF EXISTS sso_group_mappings CASCADE;
DROP TABLE IF EXISTS sso_providers CASCADE;

-- Remove feature flag
DELETE FROM feature_flags WHERE flag_key = 'sso_enabled';

-- Note: audit_event_type enum values (sso_login, sso_provider_created, etc.)
-- cannot be removed from a PostgreSQL enum. They are harmless if unused.
-- If a clean removal is needed, the enum must be recreated (complex migration).
```

---

## 11. Verification Queries

After running the migration, verify with:

```sql
-- Check tables exist
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' AND table_name IN ('sso_providers', 'sso_group_mappings');

-- Check indexes
SELECT indexname FROM pg_indexes
WHERE tablename IN ('sso_providers', 'sso_group_mappings');

-- Check audit event types include SSO values
SELECT enumlabel FROM pg_enum
WHERE enumtypid = (SELECT oid FROM pg_type WHERE typname = 'audit_event_type')
AND enumlabel LIKE 'sso_%';

-- Check feature flag
SELECT flag_key, enabled, description FROM feature_flags WHERE flag_key = 'sso_enabled';
```

Expected output:

```
 table_name
─────────────────────
 sso_providers
 sso_group_mappings

 indexname
──────────────────────────────────
 sso_providers_pkey
 sso_providers_gotrue_provider_id_key
 sso_providers_domain_key
 idx_sso_providers_domain
 idx_sso_providers_gotrue_id
 idx_sso_providers_active
 sso_group_mappings_pkey
 idx_sso_group_mappings_provider
 idx_sso_group_mappings_group

 enumlabel
────────────────────────
 sso_login
 sso_provider_created
 sso_provider_updated
 sso_provider_deleted
 sso_group_sync
 sso_connection_test

 flag_key    | enabled | description
─────────────┼─────────┼──────────────────────────────────────────────────────
 sso_enabled | false   | Enable SAML 2.0 Single Sign-On (SSO) authentication
```
