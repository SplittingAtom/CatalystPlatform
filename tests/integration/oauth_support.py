"""Shared fixtures for the Postgres-backed MCP sign-in tests.

``AUTH_TEST_DATABASE_URL`` points at a disposable Postgres server whose user
may create databases (e.g. postgres:15-alpine). ``fresh_database`` creates a
database, installs the whole fresh-install chain (docker/supabase/init/*.sql)
into it, gives it supabase-db's search_path ``auth, public`` and decoy
``auth.oauth_*`` tables (newer GoTrue versions really do own
``auth.oauth_clients``), so an unqualified name in our SQL fails.
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator
from uuid import uuid4

DB = os.environ.get("AUTH_TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[2]
INIT_DIR = ROOT / "docker/supabase/init"
INIT = INIT_DIR / "26-mcp-sign-in.sql"
MIGRATION = ROOT / "docker/supabase/migrations/add_mcp_sign_in.sql"
WEB_INIT = INIT_DIR / "30-web-sign-in-switch.sql"
WEB_MIGRATION = ROOT / "docker/supabase/migrations/add_web_sign_in_switch.sql"
TABLES = ("oauth_resources", "oauth_clients", "oauth_grants", "oauth_authorization_codes", "oauth_tokens")


SCHEMA_SNAPSHOT = """
    SELECT 'column', table_name || '.' || column_name || ' ' || data_type || ' ' || is_nullable
           || ' ' || coalesce(column_default, '')
      FROM information_schema.columns WHERE table_schema = 'public' AND table_name LIKE 'oauth\\_%'
    UNION ALL SELECT 'index', indexdef FROM pg_indexes
      WHERE schemaname = 'public' AND tablename LIKE 'oauth\\_%'
    UNION ALL SELECT 'constraint', r.relname || ' ' || k.conname || ' ' || pg_get_constraintdef(k.oid)
      FROM pg_constraint k JOIN pg_class r ON r.oid = k.conrelid
      WHERE r.relnamespace = 'public'::regnamespace AND r.relname LIKE 'oauth\\_%'
    UNION ALL SELECT 'trigger', r.relname || ' ' || t.tgname
      FROM pg_trigger t JOIN pg_class r ON r.oid = t.tgrelid
      WHERE NOT t.tgisinternal AND r.relnamespace = 'public'::regnamespace AND r.relname LIKE 'oauth\\_%'
    UNION ALL SELECT 'enum', unnest(enum_range(NULL::public.audit_event_type))::text
    ORDER BY 1, 2
"""


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _snapshot(cur) -> list:
    """The new tables' columns, indexes, constraints and triggers, and the audit
    enum. Rendered with an empty search_path so every name comes out qualified
    and two databases compare equal whatever their own search_path is."""
    cur.execute("SET search_path TO pg_catalog")
    cur.execute(SCHEMA_SNAPSHOT)
    rows = cur.fetchall()
    cur.execute("RESET search_path")
    return rows


def _connect(url: str):
    import psycopg2

    conn = psycopg2.connect(url)
    conn.autocommit = True
    return conn


def _swap_database(url: str, name: str) -> str:
    base, _, _ = url.rpartition("/")
    return f"{base}/{name}"


def _init_files() -> list[Path]:
    return sorted(INIT_DIR.glob("*.sql"))


_TOKEN = re.compile(r"""
    (?P<dollar>\$[A-Za-z_]*\$) | (?P<line>--[^\n]*) | (?P<block>/\*.*?\*/)
  | (?P<quote>'(?:[^']|'')*') | (?P<ident>"(?:[^"]|"")*") | (?P<end>;)
""", re.S | re.X)


def _statements(script: str) -> list[str]:
    """Split a script the way psql does: on semicolons outside strings,
    comments and dollar-quoted bodies."""
    out, start, pos = [], 0, 0
    while (m := _TOKEN.search(script, pos)) is not None:
        pos = m.end()
        if m.lastgroup == "dollar":
            pos = script.index(m.group(), pos) + len(m.group())
        elif m.lastgroup == "end":
            out.append(script[start:pos])
            start = pos
    out.append(script[start:])
    return [s for s in out if re.sub(r"--[^\n]*|/\*.*?\*/", "", s, flags=re.S).strip(" \n\t;")]


def _run_script(cur, path: Path) -> None:
    """One statement per round trip, each committed on its own, as psql and the
    Postgres image's init run them. (Some of the earlier init files add an enum
    value and use it later in the same file, which a single transaction refuses.)"""
    for statement in _statements(path.read_text()):
        cur.execute(statement)


@contextmanager
def fresh_database(prefix: str = "oauth_t") -> Iterator[str]:
    """A fresh database with the whole fresh-install chain applied; dropped afterwards."""
    name = f"{prefix}_{uuid4().hex[:10]}"
    admin = _connect(DB)
    admin.cursor().execute(f'CREATE DATABASE "{name}"')
    url = _swap_database(DB, name)
    try:
        conn = _connect(url)
        cur = conn.cursor()
        for path in _init_files():
            _run_script(cur, path)
        cur.execute(f'ALTER DATABASE "{name}" SET search_path TO auth, public')
        for table in TABLES:  # decoys: an unqualified name would land here
            cur.execute(f"CREATE TABLE IF NOT EXISTS auth.{table} (decoy INT)")
        conn.close()
        yield url
    finally:
        admin.cursor().execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


