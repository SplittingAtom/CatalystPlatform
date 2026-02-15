-- Migration: Add column masking fields to data_policies (Phase 2)
-- Idempotent: safe to run on existing deployments.

SET search_path TO public;

-- Add masking columns if they don't exist
ALTER TABLE data_policies ADD COLUMN IF NOT EXISTS masking_columns TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE data_policies ADD COLUMN IF NOT EXISTS masking_function VARCHAR(50);
ALTER TABLE data_policies ADD COLUMN IF NOT EXISTS masking_config JSONB NOT NULL DEFAULT '{}';

-- Add CHECK constraint for masking policy validation.
-- Drop and re-create to allow idempotent execution.
DO $$ BEGIN
    ALTER TABLE data_policies DROP CONSTRAINT IF EXISTS chk_masking_fields;
    ALTER TABLE data_policies ADD CONSTRAINT chk_masking_fields CHECK (
        policy_type != 'masking' OR (
            array_length(masking_columns, 1) > 0
            AND masking_function IS NOT NULL
            AND masking_function IN ('redact', 'hash', 'nullify', 'partial')
        )
    );
END $$;
