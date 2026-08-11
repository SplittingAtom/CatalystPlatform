-- Ingestion plan Phase 0 (spec ca722af2, CAT-154)
-- Seed the fusion_enabled feature flag. It was the only flag checked in code
-- (api/routes/fusion.py, core/scheduler/executors.py) but never seeded —
-- get_flag() returns None for missing rows, which reads as disabled, so this
-- is a no-op behaviorally; seeding makes the flag visible and toggleable in
-- the Config UI. Idempotent.

INSERT INTO feature_flags (flag_key, enabled, description)
VALUES ('fusion_enabled', FALSE, 'Enable Fusion Tables (DuckDB hot tier + Iceberg cold tier)')
ON CONFLICT (flag_key) DO NOTHING;
