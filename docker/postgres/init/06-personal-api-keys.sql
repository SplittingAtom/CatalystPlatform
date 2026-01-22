-- Personal API Keys Schema for Catalyst Data Platform
-- Self-service personal API keys for regular users with security controls

-- ============================================================================
-- EXTEND AUDIT EVENT TYPES
-- ============================================================================

-- Add new audit event types for personal API keys
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'personal_key_created';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'personal_key_rotated';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'personal_key_revoked';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'personal_key_expired';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'personal_keys_revoked_password_change';

-- ============================================================================
-- USER API KEYS TABLE
-- Personal API keys for user-level programmatic access
-- ============================================================================

CREATE TABLE IF NOT EXISTS user_api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    key_prefix VARCHAR(30) NOT NULL,       -- e.g., "pk_live_abc123def456"
    key_hash VARCHAR(255) NOT NULL,        -- bcrypt hash of the full key
    is_active BOOLEAN DEFAULT TRUE,
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL,       -- Mandatory expiration (max 30 days)
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    -- Unique constraint: one key prefix per user
    CONSTRAINT unique_user_key_prefix UNIQUE (key_prefix),
    -- Unique name per user
    CONSTRAINT unique_user_key_name UNIQUE (user_id, name),
    -- Expiration must be within 30 days of creation
    CONSTRAINT valid_expiration CHECK (expires_at <= created_at + INTERVAL '30 days'),
    -- Name length validation
    CONSTRAINT valid_key_name CHECK (char_length(name) >= 2 AND char_length(name) <= 100)
);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS trigger_user_api_keys_updated_at ON user_api_keys;
CREATE TRIGGER trigger_user_api_keys_updated_at
    BEFORE UPDATE ON user_api_keys
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Indexes for user_api_keys
CREATE INDEX IF NOT EXISTS idx_user_api_keys_user_id ON user_api_keys(user_id);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_key_prefix ON user_api_keys(key_prefix);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_is_active ON user_api_keys(is_active) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_user_api_keys_expires_at ON user_api_keys(expires_at) WHERE is_active = TRUE;

-- ============================================================================
-- ENFORCE MAX 3 KEYS PER USER
-- ============================================================================

-- Function to check and enforce max key limit
CREATE OR REPLACE FUNCTION enforce_max_user_api_keys()
RETURNS TRIGGER AS $$
DECLARE
    v_key_count INTEGER;
    v_max_keys INTEGER := 3;
BEGIN
    -- Count active keys for this user
    SELECT COUNT(*) INTO v_key_count
    FROM user_api_keys
    WHERE user_id = NEW.user_id AND is_active = TRUE;

    -- For INSERT, check if adding would exceed limit
    IF TG_OP = 'INSERT' THEN
        IF v_key_count >= v_max_keys THEN
            RAISE EXCEPTION 'Maximum % active API keys per user exceeded', v_max_keys
                USING ERRCODE = 'P0001';
        END IF;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Trigger to enforce max keys on insert
DROP TRIGGER IF EXISTS trigger_enforce_max_user_api_keys ON user_api_keys;
CREATE TRIGGER trigger_enforce_max_user_api_keys
    BEFORE INSERT ON user_api_keys
    FOR EACH ROW
    EXECUTE FUNCTION enforce_max_user_api_keys();

-- ============================================================================
-- EXPIRED KEY CLEANUP (scheduled job)
-- ============================================================================

-- Function to mark expired keys as inactive
CREATE OR REPLACE FUNCTION mark_expired_user_api_keys()
RETURNS INTEGER AS $$
DECLARE
    v_count INTEGER;
BEGIN
    UPDATE user_api_keys
    SET is_active = FALSE
    WHERE is_active = TRUE
      AND expires_at < NOW();

    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE user_api_keys IS 'Personal API keys for users with limited scope and expiration';
COMMENT ON COLUMN user_api_keys.key_prefix IS 'Prefix for identification (pk_live_xxx), not the full key';
COMMENT ON COLUMN user_api_keys.key_hash IS 'bcrypt hash of the full API key';
COMMENT ON COLUMN user_api_keys.expires_at IS 'Mandatory expiration, max 30 days from creation';

COMMENT ON FUNCTION enforce_max_user_api_keys IS 'Trigger function to enforce maximum 3 active keys per user';
COMMENT ON FUNCTION mark_expired_user_api_keys IS 'Marks expired personal API keys as inactive (call via scheduler)';
