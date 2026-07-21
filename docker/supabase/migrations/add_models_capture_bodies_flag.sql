-- Opt-in flag for Model Hub observability body capture (WS c3839763 ac-5).
--
-- Default OFF: the Live view is metadata-only. When enabled, the gateway
-- callback (with MODELS_CAPTURE_BODIES=1) attaches a REDACTED, truncated
-- prompt/response preview to request events, and the adapter stops stripping
-- it. Retention is bounded by the events:models stream (50k / 14 days).
--
-- is_feature_enabled() already treats an absent flag as false, so this insert
-- only makes the toggle discoverable in the Feature Flags UI. Idempotent.
INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('models_capture_bodies', FALSE,
        'Model Hub observability: capture REDACTED prompt/response previews in request logs (default off; metadata-only otherwise)')
ON CONFLICT (flag_key) DO NOTHING;
