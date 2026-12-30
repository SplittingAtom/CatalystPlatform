"""The groups Isotope takes its roles from (CAT-352): no database needed."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "docker/supabase/init/31-isotope-groups.sql"
MIGRATION = ROOT / "docker/supabase/migrations/add_isotope_groups.sql"
# Isotope matches these exact names (internal/identity/roles.go in its repo).
NAMES = ["Isotope Administrators", "Isotope Owners", "Isotope Members", "Isotope Viewers"]


def _body(path: Path) -> str:
    return path.read_text().rsplit("-- " + "=" * 76, 1)[1].strip()


def test_fresh_install_and_migration_are_the_same():
    assert _body(INIT) == _body(MIGRATION)


def test_the_four_groups_carry_no_permission_and_can_be_seeded_twice():
    sql = _body(MIGRATION)
    assert re.findall(r"^\('[0-9a-f-]{36}', '([^']+)',$", sql, flags=re.M) == NAMES
    assert "INSERT INTO public.groups" in sql and "ON CONFLICT DO NOTHING" in sql
    assert sql.count(", NULL)") == len(NAMES), "a group has a role"
    assert "group_permissions" not in sql and "user_groups" not in sql
