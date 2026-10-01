-- Catalyst Agents — pod-authored skills (D6 follow-up): a skill the agent wrote on its pod is
-- imported into the record with source 'agent'. Idempotent.
SET search_path TO compute, public;
ALTER TABLE compute.skills DROP CONSTRAINT IF EXISTS skills_source_check;
ALTER TABLE compute.skills ADD CONSTRAINT skills_source_check CHECK (source IN ('db', 'repo', 'seed', 'agent'));
