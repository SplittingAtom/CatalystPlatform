-- ============================================================================
-- MIGRATION: Per-version deprecation for compute builds
-- ============================================================================
-- Spec: Foundry Containers — Dockerfile-First Builds, Version Management &
-- Editor Upgrade (WS bff58c60). A deprecated version cannot be activated and
-- is refused when a new workspace tries to pin it; existing instances keep
-- running. Deprecation is soft and reversible (restore = NULL the columns).
-- ============================================================================

SET search_path TO compute, public;

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS deprecated_at TIMESTAMPTZ;

ALTER TABLE compute_builds
    ADD COLUMN IF NOT EXISTS deprecated_by UUID;

-- Version numbers must be unique per runtime. The allocator reads
-- MAX(version_number)+1 then inserts; this constraint turns a lost race into
-- an insert error instead of two builds silently sharing a version/tag.
-- Partial: legacy rows predating versioning may have NULL version_number.
CREATE UNIQUE INDEX IF NOT EXISTS uq_compute_builds_runtime_version
    ON compute_builds(runtime_id, version_number)
    WHERE version_number IS NOT NULL;
