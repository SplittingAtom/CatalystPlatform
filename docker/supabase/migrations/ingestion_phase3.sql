-- Ingestion plan Phase 3 (spec ca722af2, CAT-162)
-- Incremental schedule state: per-job state JSONB + CAS version counter.
-- State advances only after a successful Iceberg commit; writes CAS on
-- state_version (D8). Idempotent.

ALTER TABLE scheduled_jobs
    ADD COLUMN IF NOT EXISTS state JSONB NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS state_version INT NOT NULL DEFAULT 0;
