-- ============================================================================
-- Personal API Keys Table Migration
-- ============================================================================
-- This migration adds the user_api_keys table for personal API key management.
-- Personal keys are user-scoped, expire within 30 days, and have restricted
-- permissions (no super admin, no user_management access).
--
-- Run against the Supabase PostgreSQL database (port 5433)
-- ============================================================================

SET search_path TO public;

-- ============================================================================
-- PERSONAL API KEYS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS user_api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    key_prefix VARCHAR(30) NOT NULL,  -- e.g., "pk_live_abc123def456"
    key_hash VARCHAR(255) NOT NULL,   -- bcrypt hash of the full key
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_used_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,            -- NULL = never expires
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Name validation: 2-100 chars, alphanumeric + spaces/underscores/hyphens
    CONSTRAINT valid_key_name CHECK (
        char_length(name) >= 2 AND
        char_length(name) <= 100 AND
        name ~ '^[A-Za-z][A-Za-z0-9 _-]*$'
    ),
    -- Each user can only have one key with a given name
    CONSTRAINT unique_user_key_name UNIQUE (user_id, name)
);

-- Indexes for efficient lookups
CREATE INDEX IF NOT EXISTS idx_user_api_keys_user_id ON user_api_keys(user_id);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_prefix ON user_api_keys(key_prefix);
CREATE INDEX IF NOT EXISTS idx_user_api_keys_active ON user_api_keys(user_id, is_active)
    WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_user_api_keys_expires ON user_api_keys(expires_at)
    WHERE is_active = TRUE;

-- Auto-update timestamp trigger
DROP TRIGGER IF EXISTS trigger_user_api_keys_updated_at ON user_api_keys;
CREATE TRIGGER trigger_user_api_keys_updated_at
    BEFORE UPDATE ON user_api_keys
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE user_api_keys IS 'Personal API keys for programmatic access. Keys are user-scoped, expire within 365 days (or never, expires_at NULL), and have restricted permissions.';
COMMENT ON COLUMN user_api_keys.key_prefix IS 'First 16+ chars of the key for identification (pk_live_xxx...). Used to look up the key for validation.';
COMMENT ON COLUMN user_api_keys.key_hash IS 'bcrypt hash of the full API key. The actual key is only shown once at creation time.';
COMMENT ON COLUMN user_api_keys.is_active IS 'If FALSE, the key has been revoked and cannot be used for authentication.';
COMMENT ON COLUMN user_api_keys.expires_at IS 'Expiration timestamp (1-365 days from creation). NULL = never expires.';
