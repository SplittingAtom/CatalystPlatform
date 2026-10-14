-- audit_event_type: add the GBAC values models/auth.py AuditEventType writes (CAT-198).
--
-- Without them the auth_audit_log INSERT fails and rolls back the whole
-- write: any group update that changes the group's role failed outright,
-- and no group-role identity event could ever be published. Live
-- supabase-db on 2026-10-13 had none of these four. Idempotent.
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'user_group_sync';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_role_assigned';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_role_removed';
ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'group_sync_from_idp';
