-- ============================================================================
-- MIGRATION: Add storage_category enum and column to storage_buckets
-- Issue: #62 - Expand Storage Configuration with three storage categories
-- Safe to run on existing installations (idempotent)
-- ============================================================================

SET search_path TO public;

-- Create storage_category enum type
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'storage_category') THEN
        CREATE TYPE storage_category AS ENUM ('iceberg', 'logs', 'unstructured');
    END IF;
END$$;

-- Add category column with default 'iceberg' for backward compatibility
ALTER TABLE storage_buckets
    ADD COLUMN IF NOT EXISTS category storage_category NOT NULL DEFAULT 'iceberg';

-- Index for filtering by category
CREATE INDEX IF NOT EXISTS idx_storage_buckets_category
    ON storage_buckets(category);

-- Update comments
COMMENT ON COLUMN storage_buckets.category IS 'Storage category: iceberg (table data), logs (workload execution logs), unstructured (files/documents)';
