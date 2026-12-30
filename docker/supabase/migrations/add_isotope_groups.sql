-- ============================================================================
-- Groups for Isotope's roles (CAT-352)
-- ============================================================================
-- Idempotent. Mirrored for fresh installs by init/31-isotope-groups.sql.
-- Apply: psql -U supabase -d supabase < docker/supabase/migrations/add_isotope_groups.sql
-- ============================================================================

-- Isotope takes its roles from these groups, which it reads through token
-- introspection and the directory. It knows them BY NAME, so do not rename them.
-- Membership of "Isotope Administrators" is the only way to be an administrator of
-- Isotope; the other three are bound to its default project when it is installed.
-- They carry no role and no group permission: being in one gives a person nothing
-- in Catalyst.
--
-- A group of the same name that an administrator already made is left as it is,
-- with its members, and Isotope uses it.
INSERT INTO public.groups (id, name, description, role_id) VALUES
('b0000001-0000-0000-0000-000000000040', 'Isotope Administrators',
 'Administrators of Isotope, the database product. Isotope finds this group by its name: do not rename it. Gives no access in Catalyst itself.', NULL),
('b0000001-0000-0000-0000-000000000041', 'Isotope Owners',
 'Owners of the default project in Isotope, the database product. Isotope finds this group by its name: do not rename it. Gives no access in Catalyst itself.', NULL),
('b0000001-0000-0000-0000-000000000042', 'Isotope Members',
 'Members of the default project in Isotope, the database product. Isotope finds this group by its name: do not rename it. Gives no access in Catalyst itself.', NULL),
('b0000001-0000-0000-0000-000000000043', 'Isotope Viewers',
 'Viewers of the default project in Isotope, the database product. Isotope finds this group by its name: do not rename it. Gives no access in Catalyst itself.', NULL)
ON CONFLICT DO NOTHING;
