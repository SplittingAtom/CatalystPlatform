-- ============================================================================
-- STORAGE BUCKETS SCHEMA
-- Multi-bucket S3 storage configuration with quality tier routing
-- ============================================================================

-- Quality tier enum
DO $$ BEGIN
    CREATE TYPE storage_tier AS ENUM ('sandbox', 'bronze', 'silver', 'gold');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Add sandbox tier to existing enum if it doesn't exist
DO $$ BEGIN
    ALTER TYPE storage_tier ADD VALUE IF NOT EXISTS 'sandbox' BEFORE 'bronze';
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Bucket status enum
DO $$ BEGIN
    CREATE TYPE bucket_status AS ENUM ('active', 'readonly', 'disabled', 'archive');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- STORAGE BUCKETS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS storage_buckets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Bucket identification
    name VARCHAR(100) NOT NULL,                    -- Human-friendly name
    bucket_name VARCHAR(255) NOT NULL,             -- Actual S3 bucket name

    -- S3 Connection (can differ per bucket for multi-region/multi-account)
    endpoint VARCHAR(512) NOT NULL,                -- S3 endpoint URL
    region VARCHAR(50) NOT NULL DEFAULT 'us-east-1',
    access_key_id VARCHAR(255),                    -- NULL = use default credentials
    secret_access_key_encrypted TEXT,              -- Encrypted at rest (or NULL for default)

    -- Tier configuration (array to support buckets serving multiple tiers)
    tiers storage_tier[] NOT NULL DEFAULT '{bronze}',

    -- Routing priority (lower = higher priority when multiple buckets match)
    priority INTEGER NOT NULL DEFAULT 100,

    -- Warehouse path prefix within bucket
    warehouse_prefix VARCHAR(255) NOT NULL DEFAULT 'warehouse',

    -- Status and metadata
    status bucket_status NOT NULL DEFAULT 'active',
    is_default BOOLEAN DEFAULT FALSE,              -- Fallback bucket
    description TEXT,
    metadata JSONB DEFAULT '{}',

    -- Timestamps
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    -- Constraints
    CONSTRAINT valid_bucket_name CHECK (bucket_name ~ '^[a-z0-9][a-z0-9.-]*[a-z0-9]$' OR bucket_name ~ '^[a-z0-9]$'),
    CONSTRAINT unique_bucket_endpoint UNIQUE (bucket_name, endpoint),
    CONSTRAINT valid_priority CHECK (priority >= 1 AND priority <= 1000)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_storage_buckets_tiers ON storage_buckets USING GIN(tiers);
CREATE INDEX IF NOT EXISTS idx_storage_buckets_status ON storage_buckets(status) WHERE status = 'active';
-- Unique partial index to enforce single default bucket (prevents race conditions)
CREATE UNIQUE INDEX IF NOT EXISTS idx_storage_buckets_single_default
    ON storage_buckets(is_default) WHERE is_default = TRUE AND status = 'active';
CREATE INDEX IF NOT EXISTS idx_storage_buckets_priority ON storage_buckets(priority);

-- Triggers
DROP TRIGGER IF EXISTS trigger_storage_buckets_updated_at ON storage_buckets;
CREATE TRIGGER trigger_storage_buckets_updated_at
    BEFORE UPDATE ON storage_buckets
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- BUCKET HISTORY TABLE
-- Audit trail for bucket configuration changes
-- ============================================================================

CREATE TABLE IF NOT EXISTS storage_bucket_history (
    id SERIAL PRIMARY KEY,
    bucket_id UUID NOT NULL REFERENCES storage_buckets(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'delete')),
    changed_by VARCHAR(255) DEFAULT 'system',
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    previous_config JSONB,
    new_config JSONB
);

CREATE INDEX IF NOT EXISTS idx_storage_bucket_history_bucket ON storage_bucket_history(bucket_id, version DESC);

-- ============================================================================
-- NAMESPACE BUCKET OVERRIDES TABLE
-- Optional per-namespace bucket assignment overrides
-- ============================================================================

CREATE TABLE IF NOT EXISTS namespace_bucket_overrides (
    id SERIAL PRIMARY KEY,
    namespace_pattern VARCHAR(255) NOT NULL,       -- e.g., "baseball.*" or "sales.gold.*"
    bucket_id UUID NOT NULL REFERENCES storage_buckets(id) ON DELETE CASCADE,
    priority INTEGER NOT NULL DEFAULT 50,          -- Higher priority than tier-based routing
    description TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT unique_namespace_pattern UNIQUE (namespace_pattern),
    CONSTRAINT valid_override_priority CHECK (priority >= 1 AND priority <= 100)
);

CREATE INDEX IF NOT EXISTS idx_namespace_bucket_overrides_pattern ON namespace_bucket_overrides(namespace_pattern);

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Get the appropriate bucket for a given tier
CREATE OR REPLACE FUNCTION get_bucket_for_tier(p_tier storage_tier)
RETURNS TABLE (
    bucket_id UUID,
    bucket_name VARCHAR(255),
    endpoint VARCHAR(512),
    warehouse_prefix VARCHAR(255),
    region VARCHAR(50)
) AS $$
BEGIN
    RETURN QUERY
    SELECT
        sb.id,
        sb.bucket_name,
        sb.endpoint,
        sb.warehouse_prefix,
        sb.region
    FROM storage_buckets sb
    WHERE p_tier = ANY(sb.tiers)
      AND sb.status = 'active'
    ORDER BY sb.priority ASC
    LIMIT 1;

    -- Fallback to default bucket if no tier match
    IF NOT FOUND THEN
        RETURN QUERY
        SELECT
            sb.id,
            sb.bucket_name,
            sb.endpoint,
            sb.warehouse_prefix,
            sb.region
        FROM storage_buckets sb
        WHERE sb.is_default = TRUE
          AND sb.status = 'active'
        LIMIT 1;
    END IF;
END;
$$ LANGUAGE plpgsql;

-- Get bucket for namespace with override support
CREATE OR REPLACE FUNCTION resolve_bucket_for_namespace(
    p_namespace VARCHAR(255),
    p_tier storage_tier
)
RETURNS TABLE (
    bucket_id UUID,
    bucket_name VARCHAR(255),
    endpoint VARCHAR(512),
    warehouse_prefix VARCHAR(255),
    region VARCHAR(50),
    resolution_method VARCHAR(20)
) AS $$
DECLARE
    v_override_bucket_id UUID;
BEGIN
    -- Check for namespace-specific override first
    SELECT nbo.bucket_id INTO v_override_bucket_id
    FROM namespace_bucket_overrides nbo
    JOIN storage_buckets sb ON sb.id = nbo.bucket_id
    WHERE p_namespace LIKE REPLACE(REPLACE(nbo.namespace_pattern, '*', '%'), '?', '_')
      AND sb.status = 'active'
    ORDER BY nbo.priority ASC, LENGTH(nbo.namespace_pattern) DESC
    LIMIT 1;

    IF v_override_bucket_id IS NOT NULL THEN
        RETURN QUERY
        SELECT
            sb.id,
            sb.bucket_name,
            sb.endpoint,
            sb.warehouse_prefix,
            sb.region,
            'override'::VARCHAR(20)
        FROM storage_buckets sb
        WHERE sb.id = v_override_bucket_id;
        RETURN;
    END IF;

    -- Fall back to tier-based routing
    RETURN QUERY
    SELECT
        gbt.bucket_id,
        gbt.bucket_name,
        gbt.endpoint,
        gbt.warehouse_prefix,
        gbt.region,
        'tier'::VARCHAR(20)
    FROM get_bucket_for_tier(p_tier) gbt;

    -- If still no result, return default
    IF NOT FOUND THEN
        RETURN QUERY
        SELECT
            sb.id,
            sb.bucket_name,
            sb.endpoint,
            sb.warehouse_prefix,
            sb.region,
            'default'::VARCHAR(20)
        FROM storage_buckets sb
        WHERE sb.is_default = TRUE
          AND sb.status = 'active'
        LIMIT 1;
    END IF;
END;
$$ LANGUAGE plpgsql;

-- Ensure only one default bucket
CREATE OR REPLACE FUNCTION ensure_single_default_bucket()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.is_default = TRUE THEN
        UPDATE storage_buckets
        SET is_default = FALSE
        WHERE id != NEW.id AND is_default = TRUE;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_ensure_single_default ON storage_buckets;
CREATE TRIGGER trigger_ensure_single_default
    BEFORE INSERT OR UPDATE OF is_default ON storage_buckets
    FOR EACH ROW
    WHEN (NEW.is_default = TRUE)
    EXECUTE FUNCTION ensure_single_default_bucket();

-- ============================================================================
-- SEED DATA
-- Add feature flag for multi-bucket storage
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('multi_bucket_storage', FALSE, 'Enable multi-bucket S3 storage routing based on quality tiers')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE storage_buckets IS 'S3 bucket configurations with quality tier routing';
COMMENT ON TABLE storage_bucket_history IS 'Audit trail for bucket configuration changes';
COMMENT ON TABLE namespace_bucket_overrides IS 'Per-namespace bucket assignment overrides';
COMMENT ON COLUMN storage_buckets.tiers IS 'Quality tiers this bucket serves (bronze, silver, gold)';
COMMENT ON COLUMN storage_buckets.priority IS 'Routing priority - lower values have higher priority';
COMMENT ON COLUMN storage_buckets.is_default IS 'Fallback bucket when no tier match found';
COMMENT ON COLUMN storage_buckets.secret_access_key_encrypted IS 'Encrypted S3 secret key, NULL to use default credentials from environment';
