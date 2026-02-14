-- Query History table for server-side query execution tracking
-- Replaces localStorage-based history with PostgreSQL storage

CREATE TABLE IF NOT EXISTS query_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    sql TEXT NOT NULL,
    status VARCHAR(10) NOT NULL DEFAULT 'success',  -- 'success' | 'error'
    row_count INTEGER,
    duration_ms INTEGER,
    error_message TEXT,
    backend VARCHAR(20) DEFAULT 'duckdb',            -- 'duckdb' | 'datafusion'
    tables_referenced JSONB DEFAULT '[]'::jsonb,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for common query patterns
CREATE INDEX idx_qh_user_executed ON query_history(user_id, executed_at DESC);
CREATE INDEX idx_qh_status ON query_history(status);
CREATE INDEX idx_qh_duration ON query_history(duration_ms);
CREATE INDEX idx_qh_tables ON query_history USING GIN(tables_referenced);
CREATE INDEX idx_qh_sql_fts ON query_history USING GIN(to_tsvector('english', sql));

-- Auto-update trigger (reuses existing function from 01-catalyst-app-schema.sql)
CREATE TRIGGER update_query_history_updated_at
    BEFORE UPDATE ON query_history
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();
