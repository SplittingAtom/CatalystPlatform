-- Catalyst Agents — default-on skills (D6 follow-up): a skill whose SKILL.md declares
-- metadata.catalyst.default_enabled is on for every user who can see it; this column
-- records the users (or workspace defaults) that turned such a skill off. Idempotent.
SET search_path TO compute, public;
ALTER TABLE compute.agent_user_settings ADD COLUMN IF NOT EXISTS disabled_skills UUID[];
ALTER TABLE compute.agent_workspace_defaults ADD COLUMN IF NOT EXISTS disabled_skills UUID[];
