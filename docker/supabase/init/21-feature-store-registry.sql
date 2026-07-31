-- Feature Store registry — base-schema mirror of
-- docker/supabase/migrations/feature_store_registry.sql (CAT-132) plus
-- feature_store_training_p2.sql (CAT-137/139/140).
-- Runs automatically on fresh databases via the init ConfigMap.
-- NOTE: the 'feature_dataset_build' job_type enum value is added in
-- 01-catalyst-app-schema.sql-adjacent migration on live DBs; fresh installs
-- get it here (enum exists by the time this file runs).
ALTER TYPE job_type ADD VALUE IF NOT EXISTS 'feature_dataset_build';

BEGIN;
SET search_path TO public;

CREATE TABLE IF NOT EXISTS feature_entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT UNIQUE NOT NULL,
    description TEXT,
    key_columns JSONB NOT NULL,          -- ["customer_id"] — ordered, composite allowed
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS feature_views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT UNIQUE NOT NULL,
    entity_id UUID NOT NULL REFERENCES feature_entities(id),
    table_namespace TEXT NOT NULL,
    table_name TEXT NOT NULL,
    event_time_column TEXT NOT NULL,
    feature_columns JSONB NOT NULL,      -- [{"name": "...", "description": "..."}]
    ttl_seconds BIGINT,
    description TEXT,
    owner TEXT,
    tags JSONB NOT NULL DEFAULT '[]',
    online_enabled BOOLEAN NOT NULL DEFAULT false,   -- reserved for the online phase
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS training_datasets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    spine JSONB NOT NULL,                -- {"type": "table"|"sql", ...}
    feature_view_refs JSONB NOT NULL,    -- [{"view_id": ..., "columns": [...]}]
    snapshot_pins JSONB NOT NULL,        -- {"analytics.customer_daily": 8127349871234}
    output JSONB NOT NULL,               -- {"type": "iceberg", "namespace": ..., "table": ...}
    status TEXT NOT NULL CHECK (status IN ('pending', 'building', 'ready', 'failed', 'cancelling', 'cancelled')),
    row_count BIGINT,
    error_message TEXT,
    build_report JSONB NOT NULL DEFAULT '{}',  -- generated SQL, selected columns, warnings (CAT-139 regenerate contract)
    build_job_id UUID,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_feature_views_entity ON feature_views (entity_id);
CREATE INDEX IF NOT EXISTS idx_feature_views_table ON feature_views (table_namespace, table_name);
CREATE INDEX IF NOT EXISTS idx_training_datasets_status ON training_datasets (status);

-- updated_at trigger (function ships in the base schema; guard for safety)
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS update_feature_views_updated_at ON feature_views;
CREATE TRIGGER update_feature_views_updated_at
    BEFORE UPDATE ON feature_views
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS update_training_datasets_updated_at ON training_datasets;
CREATE TRIGGER update_training_datasets_updated_at
    BEFORE UPDATE ON training_datasets
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- GBAC module registration (mirrors SEED_MODULES in core/module_registry.py)
INSERT INTO modules (key, display_name, description, is_protected)
VALUES ('features', 'Features', 'Feature store: entities, feature views, training datasets', true)
ON CONFLICT (key) DO NOTHING;

COMMIT;
