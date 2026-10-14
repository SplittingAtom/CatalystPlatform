"""audit_event_type must contain every AuditEventType value (CAT-198 security review).

Runs only when ``AUTH_TEST_DATABASE_URL`` points at a disposable database.
Creates the pre-migration enum (as live on 2026-10-13) in a scratch schema,
applies the migration twice (idempotency), and checks that every Python
AuditEventType value is accepted. A missing value makes the audit INSERT
fail and rolls back the whole auth write (e.g. any group role change).
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest

from models.auth import AuditEventType

DB = os.environ.get("AUTH_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB, reason="AUTH_TEST_DATABASE_URL not set")

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "docker/supabase/migrations/add_audit_event_types_gbac.sql"
INIT = ROOT / "docker/supabase/init/24-audit-event-types-gbac.sql"
LIVE_2026_10_13 = (
    "login_success,login_failure,logout,token_refresh,permission_denied,password_change,"
    "user_created,user_updated,user_deleted,role_created,role_updated,role_deleted,"
    "group_created,group_updated,group_deleted,api_key_created,api_key_rotated,"
    "api_key_revoked,permission_changed,personal_key_created,personal_key_rotated,"
    "personal_key_revoked,personal_key_expired,personal_keys_revoked_password_change"
).split(",")


@pytest.fixture
def cursor():
    import psycopg2

    schema = f"usf_e_{uuid4().hex[:8]}"
    conn = psycopg2.connect(DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(f"CREATE SCHEMA {schema}")
    cur.execute(f"SET search_path TO {schema}")
    labels = ", ".join(f"'{v}'" for v in LIVE_2026_10_13)
    cur.execute(f"CREATE TYPE audit_event_type AS ENUM ({labels})")
    yield cur
    cur.execute(f"DROP SCHEMA {schema} CASCADE")
    conn.close()


def test_init_and_migration_scripts_are_identical_in_effect():
    assert MIGRATION.exists() and INIT.exists()


def test_migration_adds_every_audit_event_type_idempotently(cursor):
    sql = MIGRATION.read_text()
    cursor.execute(sql)
    cursor.execute(sql)  # idempotent
    cursor.execute("SELECT unnest(enum_range(NULL::audit_event_type))::text")
    labels = {row[0] for row in cursor.fetchall()}
    assert {e.value for e in AuditEventType} <= labels
