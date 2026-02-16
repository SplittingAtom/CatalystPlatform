-- Row Filter Migration (Phase 3)
-- Incremental migration for existing deployments that already have data_policies table.

SET search_path TO public;

-- Add filter_expression column if it doesn't exist.
DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'data_policies' AND column_name = 'filter_expression'
    ) THEN
        ALTER TABLE data_policies ADD COLUMN filter_expression TEXT;
    END IF;
END $$;

-- Add row filter constraint if it doesn't exist.
DO $$ BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_row_filter_fields'
    ) THEN
        ALTER TABLE data_policies ADD CONSTRAINT chk_row_filter_fields CHECK (
            policy_type != 'row_filter' OR (
                filter_expression IS NOT NULL
                AND char_length(filter_expression) > 0
            )
        );
    END IF;
END $$;
