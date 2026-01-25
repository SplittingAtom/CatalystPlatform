-- Functions Module Schema
-- Enables users to create Python functions exposed as REST API endpoints

-- Use public schema for Catalyst app tables (auth schema is reserved for GoTrue)
SET search_path TO public;

-- ============================================================================
-- ENUMS
-- ============================================================================

DO $$ BEGIN
    CREATE TYPE function_status AS ENUM ('enabled', 'disabled', 'error');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE function_visibility AS ENUM ('private', 'group', 'public');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

DO $$ BEGIN
    CREATE TYPE function_change_type AS ENUM ('create', 'update', 'restore');
EXCEPTION
    WHEN duplicate_object THEN null;
END $$;

-- ============================================================================
-- FUNCTIONS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS functions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    description TEXT,
    code TEXT NOT NULL,
    parameters JSONB DEFAULT '[]',  -- [{name, type, required, default, description}]
    return_type VARCHAR(50) DEFAULT 'any',  -- 'value', 'dataframe', 'any'
    status function_status DEFAULT 'disabled',
    visibility function_visibility DEFAULT 'private',
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    version INTEGER DEFAULT 1,
    last_executed_at TIMESTAMPTZ,
    execution_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT valid_function_name CHECK (name ~ '^[a-z][a-z0-9_]*$')
);

DROP TRIGGER IF EXISTS trigger_functions_updated_at ON functions;
CREATE TRIGGER trigger_functions_updated_at
    BEFORE UPDATE ON functions
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

CREATE INDEX IF NOT EXISTS idx_functions_owner ON functions(owner_id);
CREATE INDEX IF NOT EXISTS idx_functions_status ON functions(status) WHERE status = 'enabled';
CREATE INDEX IF NOT EXISTS idx_functions_visibility ON functions(visibility);
CREATE INDEX IF NOT EXISTS idx_functions_updated ON functions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_functions_name ON functions(name);

-- Full-text search index
CREATE INDEX IF NOT EXISTS idx_functions_search ON functions USING gin(
    to_tsvector('english', coalesce(name, '') || ' ' || coalesce(description, '') || ' ' || coalesce(code, ''))
);

-- ============================================================================
-- GROUP ACCESS TABLE (for visibility='group')
-- ============================================================================

CREATE TABLE IF NOT EXISTS function_group_access (
    function_id UUID NOT NULL REFERENCES functions(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (function_id, group_id)
);

CREATE INDEX IF NOT EXISTS idx_function_group_access_function ON function_group_access(function_id);
CREATE INDEX IF NOT EXISTS idx_function_group_access_group ON function_group_access(group_id);

-- ============================================================================
-- VERSION HISTORY TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS function_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    function_id UUID NOT NULL REFERENCES functions(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    code TEXT NOT NULL,
    parameters JSONB,
    change_type function_change_type NOT NULL,
    changed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    CONSTRAINT unique_function_version UNIQUE (function_id, version)
);

CREATE INDEX IF NOT EXISTS idx_function_versions_function ON function_versions(function_id, version DESC);

-- ============================================================================
-- EXECUTION LOGS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS function_executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    function_id UUID NOT NULL REFERENCES functions(id) ON DELETE CASCADE,
    executed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    parameters JSONB,
    result_type VARCHAR(20),  -- 'value', 'dataframe', 'error'
    result_preview TEXT,  -- First 1KB of result
    row_count INTEGER,
    execution_time_ms INTEGER,
    error_message TEXT,
    executed_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_function_executions_function ON function_executions(function_id, executed_at DESC);
CREATE INDEX IF NOT EXISTS idx_function_executions_executed_by ON function_executions(executed_by);
CREATE INDEX IF NOT EXISTS idx_function_executions_executed_at ON function_executions USING BRIN(executed_at);

-- ============================================================================
-- TRIGGERS
-- ============================================================================

-- Auto-increment version on code/parameters change
CREATE OR REPLACE FUNCTION increment_function_version()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.code IS DISTINCT FROM NEW.code OR OLD.parameters IS DISTINCT FROM NEW.parameters THEN
        NEW.version = OLD.version + 1;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_function_version ON functions;
CREATE TRIGGER trigger_function_version
    BEFORE UPDATE ON functions
    FOR EACH ROW
    EXECUTE FUNCTION increment_function_version();

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Check if user can view a function based on visibility
CREATE OR REPLACE FUNCTION can_view_function(p_user_id UUID, p_function_id UUID)
RETURNS BOOLEAN AS $$
DECLARE
    v_visibility function_visibility;
    v_owner_id UUID;
    v_has_group_access BOOLEAN;
BEGIN
    SELECT visibility, owner_id INTO v_visibility, v_owner_id
    FROM functions WHERE id = p_function_id;

    IF NOT FOUND THEN
        RETURN FALSE;
    END IF;

    -- Owner can always view
    IF v_owner_id = p_user_id THEN
        RETURN TRUE;
    END IF;

    CASE v_visibility
        WHEN 'public' THEN
            RETURN TRUE;
        WHEN 'group' THEN
            SELECT EXISTS (
                SELECT 1
                FROM function_group_access fga
                JOIN user_groups ug ON ug.group_id = fga.group_id
                WHERE fga.function_id = p_function_id AND ug.user_id = p_user_id
            ) INTO v_has_group_access;
            RETURN v_has_group_access;
        WHEN 'private' THEN
            RETURN FALSE;
        ELSE
            RETURN FALSE;
    END CASE;
END;
$$ LANGUAGE plpgsql;

-- Check if user can invoke a function (enabled + visible)
CREATE OR REPLACE FUNCTION can_invoke_function(p_user_id UUID, p_function_id UUID)
RETURNS BOOLEAN AS $$
DECLARE
    v_status function_status;
BEGIN
    SELECT status INTO v_status
    FROM functions WHERE id = p_function_id;

    IF NOT FOUND OR v_status != 'enabled' THEN
        RETURN FALSE;
    END IF;

    RETURN can_view_function(p_user_id, p_function_id);
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('functions_enabled', FALSE, 'Enable Functions module for creating Python REST endpoints')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE functions IS 'Python functions exposed as REST API endpoints';
COMMENT ON TABLE function_group_access IS 'Group-based access control for functions with group visibility';
COMMENT ON TABLE function_versions IS 'Version history for function code and parameters';
COMMENT ON TABLE function_executions IS 'Execution logs for function invocations';
COMMENT ON COLUMN functions.parameters IS 'JSON array of parameter definitions: [{name, type, required, default, description}]';
COMMENT ON COLUMN functions.return_type IS 'Expected return type: value (scalar), dataframe, or any';
COMMENT ON COLUMN functions.status IS 'Function status: enabled (callable via API), disabled (not callable), error (validation failed)';
