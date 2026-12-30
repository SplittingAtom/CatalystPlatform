-- ============================================================================
-- S3 drop-zone — CAT-167 (docs/ingestion/dropzone.md)
-- ============================================================================
-- Apply before rolling out the API image:
--   psql -U supabase -d supabase < docker/supabase/migrations/add_dropzone.sql
-- Idempotent: never changes a flag that is already there.
-- ============================================================================

INSERT INTO public.feature_flags (flag_key, enabled, description) VALUES
    ('dropzone_enabled', FALSE, 'Ingest files dropped in the S3 landing bucket into tables')
ON CONFLICT (flag_key) DO NOTHING;

-- Optional per-table settings. A table without a row gets: append, no schema
-- evolution, format detected from the file. There is deliberately no key column:
-- upsert keys come only from the table's identifier fields.
CREATE TABLE IF NOT EXISTS public.dropzone_rules (
    target_table VARCHAR(255) PRIMARY KEY
        CHECK (target_table ~ '^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$'),
    mode VARCHAR(20) NOT NULL DEFAULT 'append'
        CHECK (mode IN ('append', 'overwrite', 'upsert')),
    evolve_schema BOOLEAN NOT NULL DEFAULT FALSE,
    file_format VARCHAR(20)
        CHECK (file_format IN ('csv', 'json', 'parquet', 'arrow', 'xlsx')),
    delimiter VARCHAR(1) NOT NULL DEFAULT ',' CHECK (char_length(delimiter) = 1),
    sheet_name VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- One standing job per table. Two would keep two ledgers and load a file twice.
CREATE UNIQUE INDEX IF NOT EXISTS idx_scheduled_jobs_dropzone_target
    ON public.scheduled_jobs ((config->>'target_table'))
    WHERE job_type = 'ingestion' AND config->>'source_type' = 'dropzone';
