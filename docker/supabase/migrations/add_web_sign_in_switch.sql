-- ============================================================================
-- Web applications get their own sign-in switch (CAT-369)
-- ============================================================================
-- mcp_sign_in_enabled governs the MCP servers only; web_sign_in_enabled governs
-- web applications that sign people in through Catalyst.
--
-- Apply BEFORE rolling out an API image that reads these: that image selects the
-- new column and treats a missing switch as off. The previous image ignores both.
-- Then mark each web application: PUT /oauth/admin/resources/<slug> with "kind": "web".
--
-- Idempotent. Mirrored for fresh installs by init/30-web-sign-in-switch.sql.
-- Apply: psql -U supabase -d supabase < docker/supabase/migrations/add_web_sign_in_switch.sql
-- ============================================================================

-- What a resource is decides which switch governs it. Everything registered so
-- far keeps being an MCP server until an administrator says otherwise.
ALTER TABLE public.oauth_resources ADD COLUMN IF NOT EXISTS kind VARCHAR(10) NOT NULL DEFAULT 'mcp';
ALTER TABLE public.oauth_resources DROP CONSTRAINT IF EXISTS oauth_resources_kind_check;
ALTER TABLE public.oauth_resources ADD CONSTRAINT oauth_resources_kind_check CHECK (kind IN ('mcp', 'web'));

-- Seeded once, with the value the one switch has today: an install that had
-- turned sign-in off does not find part of it on again after the upgrade.
INSERT INTO public.feature_flags (flag_key, enabled, description)
SELECT 'web_sign_in_enabled',
       COALESCE((SELECT enabled FROM public.feature_flags WHERE flag_key = 'mcp_sign_in_enabled'), TRUE),
       'Sign-in (OAuth 2.1) for web applications that use Catalyst for sign-in, such as Hadron. Off: nobody can sign in to them and their sessions are refused'
ON CONFLICT (flag_key) DO NOTHING;
