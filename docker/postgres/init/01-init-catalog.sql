-- PyIceberg SQL catalog schema for PostgreSQL
-- This creates the tables needed by pyiceberg's SQL catalog implementation

-- Namespaces table
CREATE TABLE IF NOT EXISTS iceberg_namespace_properties (
    catalog_name VARCHAR(255) NOT NULL,
    namespace VARCHAR(255) NOT NULL,
    property_key VARCHAR(255) NOT NULL,
    property_value VARCHAR(255),
    PRIMARY KEY (catalog_name, namespace, property_key)
);

-- Tables table
CREATE TABLE IF NOT EXISTS iceberg_tables (
    catalog_name VARCHAR(255) NOT NULL,
    table_namespace VARCHAR(255) NOT NULL,
    table_name VARCHAR(255) NOT NULL,
    metadata_location VARCHAR(1000),
    previous_metadata_location VARCHAR(1000),
    PRIMARY KEY (catalog_name, table_namespace, table_name)
);

-- Create indexes for better query performance
CREATE INDEX IF NOT EXISTS idx_namespace_catalog
    ON iceberg_namespace_properties(catalog_name);
CREATE INDEX IF NOT EXISTS idx_tables_namespace
    ON iceberg_tables(catalog_name, table_namespace);

-- Fusion Tables
CREATE TABLE IF NOT EXISTS fusion_tables (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    catalog_name VARCHAR(128) NOT NULL,
    namespace VARCHAR(128) NOT NULL,
    table_name VARCHAR(128) NOT NULL,
    hot_tier_path VARCHAR(1024) NOT NULL,
    hot_row_count BIGINT NOT NULL DEFAULT 0,
    hot_size_bytes BIGINT NOT NULL DEFAULT 0,
    hot_oldest_timestamp TIMESTAMP,
    compaction_strategy VARCHAR(20) NOT NULL DEFAULT 'both',
    row_threshold INTEGER NOT NULL DEFAULT 50000,
    time_threshold_hours INTEGER NOT NULL DEFAULT 6,
    target_file_size_mb INTEGER NOT NULL DEFAULT 128,
    last_compaction_at TIMESTAMP,
    created_by UUID,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE (catalog_name, namespace, table_name)
);

CREATE TABLE IF NOT EXISTS compaction_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    fusion_table_id UUID NOT NULL REFERENCES fusion_tables(id) ON DELETE CASCADE,
    started_at TIMESTAMP NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMP,
    status VARCHAR(20) NOT NULL DEFAULT 'running',
    rows_compacted BIGINT,
    parquet_bytes BIGINT,
    parquet_path TEXT,
    error_message TEXT,
    duration_ms INTEGER
);

CREATE INDEX IF NOT EXISTS idx_fusion_tables_lookup ON fusion_tables(catalog_name, namespace, table_name);
CREATE INDEX IF NOT EXISTS idx_compaction_history_table ON compaction_history(fusion_table_id, started_at DESC);

-- Grant permissions
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO catalyst;
