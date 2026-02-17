-- Migration: Alter property_value column to TEXT for large values (e.g., ER diagrams)
-- This is idempotent and safe to run on existing containers.
DO $$ BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'iceberg_namespace_properties'
      AND column_name = 'property_value'
      AND data_type = 'character varying'
  ) THEN
    ALTER TABLE iceberg_namespace_properties ALTER COLUMN property_value TYPE TEXT;
  END IF;
END $$;
