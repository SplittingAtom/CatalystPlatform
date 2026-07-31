-- Feature Store P2 — training-dataset build machinery (CAT-137/139/140,
-- spec "Feature Store — Offline Registry over Iceberg Tables" 3f95f4fa v0.2).
--
-- Additive changes on top of feature_store_registry.sql:
--   * training_datasets gains build bookkeeping: error_message (honest
--     failed/timeout/cancel reasons, CAT-137), build_report (generated SQL,
--     selected columns, validation warnings — the byte-identical regenerate
--     contract, CAT-139), build_job_id (the scheduler job driving the
--     build), updated_at/completed_at.
--   * status CHECK grows 'cancelling' (API-requested cancel, polled by the
--     build watchdog) and 'cancelled'.
--   * job_type enum gains 'feature_dataset_build' — builds run as workloads
--     through the existing scheduler (CAT-140).
--
-- Idempotent; migrations are NOT auto-run (CAT-121) — apply by hand:
--   kubectl exec -i -n catalyst supabase-db-0 -- \
--     psql -U supabase -d supabase -v ON_ERROR_STOP=1 -f - < feature_store_training_p2.sql
-- Mirrored into docker/supabase/init/21-feature-store-registry.sql for fresh DBs.

-- ALTER TYPE ... ADD VALUE cannot run inside a transaction block.
ALTER TYPE job_type ADD VALUE IF NOT EXISTS 'feature_dataset_build';

BEGIN;
SET search_path TO public;

ALTER TABLE training_datasets
    ADD COLUMN IF NOT EXISTS error_message TEXT,
    ADD COLUMN IF NOT EXISTS build_report JSONB NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS build_job_id UUID,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

ALTER TABLE training_datasets DROP CONSTRAINT IF EXISTS training_datasets_status_check;
ALTER TABLE training_datasets ADD CONSTRAINT training_datasets_status_check
    CHECK (status IN ('pending', 'building', 'ready', 'failed', 'cancelling', 'cancelled'));

DROP TRIGGER IF EXISTS update_training_datasets_updated_at ON training_datasets;
CREATE TRIGGER update_training_datasets_updated_at
    BEFORE UPDATE ON training_datasets
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

COMMIT;
