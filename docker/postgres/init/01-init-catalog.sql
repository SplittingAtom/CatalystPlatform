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

-- Grant permissions
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO catalyst;
