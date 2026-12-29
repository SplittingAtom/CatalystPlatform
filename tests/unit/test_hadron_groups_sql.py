"""The groups for signing in to Hadron (CAT-365): no database needed."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INIT = ROOT / "docker/supabase/init/27-hadron-groups.sql"
MIGRATION = ROOT / "docker/supabase/migrations/add_hadron_groups.sql"


def _body(path: Path) -> str:
    return path.read_text().rsplit("-- " + "=" * 76, 1)[1].strip()


def test_fresh_install_and_migration_are_the_same():
    assert _body(INIT) == _body(MIGRATION)


def test_groups_carry_no_permission_and_can_be_seeded_twice():
    sql = _body(MIGRATION)
    assert "INSERT INTO public.groups" in sql and "ON CONFLICT DO NOTHING" in sql
    assert sql.count(", NULL)") == 2, "a group has a role"
    assert "group_permissions" not in sql and "user_groups" not in sql
