-- ============================================================================
-- Access level 'admin' (permission vocabulary, ADR 0001)
-- ============================================================================
-- Adds the 'admin' access level: a per-module bundle of every declared action
-- including 'manage' (docs/adr/0001-permission-vocabulary.md). It ranks above
-- 'contributor'; AFTER 'contributor' keeps the enum's sort order equal to the
-- Python AccessLevel order, so MAX()/GREATEST() in get_effective_permission
-- and has_access keep their max-merge semantics. 'admin' is NOT super admin.
--
-- Idempotent (IF NOT EXISTS). Existing rows are unchanged.
--
-- Run after: 01-catalyst-app-schema.sql (creates access_level)
-- Mirrored for existing databases by migrations/add_access_level_admin.sql
-- ============================================================================

ALTER TYPE access_level ADD VALUE IF NOT EXISTS 'admin' AFTER 'contributor';
