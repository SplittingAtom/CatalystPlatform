-- ============================================================================
-- Groups for signing in to Hadron (CAT-365)
-- ============================================================================
-- Idempotent. Mirrored for fresh installs by init/27-hadron-groups.sql.
-- Apply: psql -U supabase -d supabase < docker/supabase/migrations/add_hadron_groups.sql
-- ============================================================================

-- Two groups for people who use Hadron's web UI. Hadron reads them through token
-- introspection and knows them by id, so they may be renamed. They carry no role
-- and no group permission: being in one gives a person nothing in Catalyst.
--
-- A group of the same name that an administrator already made is left as it is;
-- Hadron is then given that group's id.
INSERT INTO public.groups (id, name, description, role_id) VALUES
('b0000001-0000-0000-0000-000000000030', 'Hadron Administrators',
 'Administrators of Hadron, the ticketing system. Gives no access in Catalyst itself.', NULL),
('b0000001-0000-0000-0000-000000000031', 'Hadron Users',
 'People who may sign in to Hadron, the ticketing system. Gives no access in Catalyst itself.', NULL)
ON CONFLICT DO NOTHING;
