-- ============================================================================
-- Event Hub Subscriptions Migration
-- ============================================================================
-- Adds the event_subscriptions and webhook_deliveries tables backing the
-- Event Hub subscription API (api/routes/event_hub.py) and the webhook
-- delivery worker (core/webhook_delivery_worker.py).
--
-- The DDL matches docs/specs/event-hub-spec.md §13 and the columns read by
-- core/event_subscription_repository.py. Existing deployments where these
-- tables were created by hand are unaffected — every statement is
-- idempotent (IF NOT EXISTS / ON CONFLICT), so the migration is safe to
-- re-run.
--
-- Run against the Supabase App DB:
--   sudo kubectl exec -i supabase-db-0 -n catalyst -- \
--     psql -U supabase -d supabase < add_event_subscriptions.sql
-- ============================================================================

SET search_path TO public;

-- ============================================================================
-- EVENT SUBSCRIPTIONS TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS event_subscriptions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID REFERENCES users(id) ON DELETE CASCADE,
    delivery        VARCHAR(20) NOT NULL,  -- 'sse', 'webhook', 'consumer_group'
    streams         TEXT[] NOT NULL,
    event_types     TEXT[],                -- NULL = all events on subscribed streams
    filters         JSONB DEFAULT '{}',
    webhook_url     TEXT,
    webhook_secret  TEXT,                  -- encrypted
    consumer_group  VARCHAR(100),
    is_active       BOOLEAN DEFAULT true,
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_event_subscriptions_user_id
    ON event_subscriptions(user_id);
CREATE INDEX IF NOT EXISTS idx_event_subscriptions_delivery
    ON event_subscriptions(delivery) WHERE is_active = true;
CREATE INDEX IF NOT EXISTS idx_event_subscriptions_streams
    ON event_subscriptions USING GIN (streams);

-- ============================================================================
-- WEBHOOK DELIVERIES TABLE
-- ============================================================================

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subscription_id UUID REFERENCES event_subscriptions(id) ON DELETE CASCADE,
    event_id        VARCHAR(50) NOT NULL,  -- Valkey stream entry ID
    event_type      VARCHAR(100) NOT NULL,
    payload         JSONB DEFAULT '{}',
    status          VARCHAR(20) NOT NULL,  -- 'pending', 'delivered', 'failed', 'exhausted'
    attempts        INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    next_retry_at   TIMESTAMPTZ,
    response_code   INTEGER,
    error_message   TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_pending
    ON webhook_deliveries(created_at)
    WHERE status IN ('pending', 'failed');
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_subscription_id
    ON webhook_deliveries(subscription_id);

-- ============================================================================
-- FEATURE FLAG
-- ============================================================================

INSERT INTO feature_flags (flag_key, enabled, description) VALUES
    ('event_hub_enabled', FALSE, 'Enable the Event Hub for real-time event streaming')
ON CONFLICT (flag_key) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE event_subscriptions IS 'Event Hub subscriptions (SSE, webhook, consumer_group deliveries)';
COMMENT ON COLUMN event_subscriptions.filters IS 'Subject-level filters (glob patterns on subject fields)';
COMMENT ON COLUMN event_subscriptions.consumer_group IS 'Valkey consumer-group name for consumer_group delivery';
COMMENT ON TABLE webhook_deliveries IS 'Outbound webhook delivery attempts for event subscriptions';
