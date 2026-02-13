-- Migration: Add expression column to entity_fields for computed fields
-- Run this migration if you have an existing database

-- Add expression column
ALTER TABLE public.entity_fields
ADD COLUMN IF NOT EXISTS expression TEXT;

-- Make source_table_id nullable (for computed fields)
ALTER TABLE public.entity_fields
ALTER COLUMN source_table_id DROP NOT NULL;

-- Make source_column nullable (for computed fields)
ALTER TABLE public.entity_fields
ALTER COLUMN source_column DROP NOT NULL;

-- Add constraint: either source_column or expression must be set
-- First drop if exists (for idempotency)
ALTER TABLE public.entity_fields
DROP CONSTRAINT IF EXISTS field_has_source;

ALTER TABLE public.entity_fields
ADD CONSTRAINT field_has_source
CHECK (source_column IS NOT NULL OR expression IS NOT NULL);

-- Add comment
COMMENT ON COLUMN public.entity_fields.expression IS 'SQL expression for computed fields (e.g., CONCAT(alias.col1, alias.col2))';
