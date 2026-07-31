-- Feature Store P1 registry (CAT-132, spec "Feature Store — Offline Registry
-- over Iceberg Tables" 3f95f4fa v0.2).
--
-- Three tables, exactly as the spec's "Registry schema (PostgreSQL)" section:
--   feature_entities   — named join keys; key_columns JSONB, composite keys
--                        are first-class (D4)
--   feature_views      — annotations on existing Iceberg tables;
--                        online_enabled reserved for the online phase (P4)
--   training_datasets  — P2 builds write here; the schema lands now so P2 is
--                        additive (status: pending|building|ready|failed)
--
-- table_namespace stores the dotted "catalog.namespace" form used by
-- core.catalog identifiers (e.g. "nyc.taxi"), table_name the bare table name.
--
-- Also registers the "features" GBAC module (D7: the product surface is named
-- "Features" everywhere).
--
-- Idempotent; migrations are NOT auto-run (CAT-121) — apply by hand:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < feature_store_registry.sql
-- Mirrors docker/supabase/init/21-feature-store-registry.sql for fresh databases.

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
    status TEXT NOT NULL CHECK (status IN ('pending', 'building', 'ready', 'failed')),
    row_count BIGINT,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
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

-- GBAC module registration (mirrors SEED_MODULES in core/module_registry.py)
INSERT INTO modules (key, display_name, description, is_protected)
VALUES ('features', 'Features', 'Feature store: entities, feature views, training datasets', true)
ON CONFLICT (key) DO NOTHING;

COMMIT;
