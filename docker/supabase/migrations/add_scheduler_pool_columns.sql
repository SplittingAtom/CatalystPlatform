-- Migration: Add worker_pool_id and execution_mode to scheduled_jobs
-- These columns are required by the scheduler code but were missing from the schema.

-- Create execution_mode enum if it doesn't exist
DO $$ BEGIN
    CREATE TYPE execution_mode AS ENUM ('local', 'reactor');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- Add worker_pool_id column (references worker_pools)
DO $$ BEGIN
    ALTER TABLE scheduled_jobs
        ADD COLUMN worker_pool_id UUID REFERENCES worker_pools(id) ON DELETE SET NULL;
EXCEPTION
    WHEN duplicate_column THEN null;
END $$;

-- Add execution_mode column (as varchar for compatibility, matching existing pattern)
DO $$ BEGIN
    ALTER TABLE scheduled_jobs
        ADD COLUMN execution_mode VARCHAR(20) NOT NULL DEFAULT 'local';
EXCEPTION
    WHEN duplicate_column THEN null;
END $$;

-- Ensure default is 'local' (may have been 'sequential' from earlier migration)
ALTER TABLE scheduled_jobs ALTER COLUMN execution_mode SET DEFAULT 'local';

-- Add index for worker pool lookups
CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_worker_pool ON scheduled_jobs(worker_pool_id);
