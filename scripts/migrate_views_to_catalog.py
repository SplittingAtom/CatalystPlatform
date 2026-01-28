#!/usr/bin/env python3
"""
Migration script to move views tables from Supabase App DB to Iceberg Catalog DB.

This script:
1. Connects to both databases (Supabase and Catalog)
2. Exports all rows from each views-related table in Supabase
3. Inserts them into corresponding tables in Catalog DB
4. Verifies row counts match

Usage:
    python scripts/migrate_views_to_catalog.py [--dry-run] [--skip-verify]

Options:
    --dry-run       Show what would be migrated without actually writing
    --skip-verify   Skip post-migration verification

Requirements:
    - Both PostgreSQL databases must be running and accessible
    - Environment variables for both databases must be configured
    - Views schema must already exist in Catalog DB
"""

import argparse
import os
import sys
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(env_path: Path) -> dict[str, str]:
    """Load environment variables from .env file."""
    env_vars = {}
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    env_vars[key.strip()] = value.strip()
    return env_vars


# Tables to migrate in dependency order
# Tables with no FK dependencies come first
TABLES_TO_MIGRATE = [
    "views",           # Main table (no internal FK deps)
    "view_schemas",    # Depends on views
    "view_versions",   # Depends on views
    "view_version_log",  # Depends on views
    "view_tags",       # No FK deps
    "view_tag_associations",  # Depends on views, view_tags
    "view_group_access",  # Depends on views
    "view_stars",      # Depends on views
]


def get_supabase_connection():
    """Create connection to Supabase App DB."""
    try:
        import psycopg2
    except ImportError:
        print("Error: psycopg2 is required. Install it with: pip install psycopg2-binary")
        sys.exit(1)

    host = os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost"))
    port = os.getenv("APP_DB_PORT", os.getenv("SUPABASE_DB_PORT", "5433"))
    database = os.getenv("APP_DB_DATABASE", "supabase")
    user = os.getenv("APP_DB_USER", "supabase")
    password = os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", ""))

    return psycopg2.connect(
        host=host,
        port=int(port),
        database=database,
        user=user,
        password=password,
    )


def get_catalog_connection():
    """Create connection to Iceberg Catalog DB."""
    try:
        import psycopg2
    except ImportError:
        print("Error: psycopg2 is required. Install it with: pip install psycopg2-binary")
        sys.exit(1)

    host = os.getenv("CATALOG_PG_HOST", "localhost")
    port = os.getenv("CATALOG_PG_PORT", "5432")
    database = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
    user = os.getenv("CATALOG_PG_USER", "catalyst")
    password = os.getenv("CATALOG_PG_PASSWORD", "")

    return psycopg2.connect(
        host=host,
        port=int(port),
        database=database,
        user=user,
        password=password,
    )


def table_exists(cursor, table_name: str) -> bool:
    """Check if a table exists in the database."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = %s
        )
        """,
        (table_name,),
    )
    return cursor.fetchone()[0]


def get_table_columns(cursor, table_name: str) -> list[str]:
    """Get column names for a table."""
    cursor.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table_name,),
    )
    return [row[0] for row in cursor.fetchall()]


def get_row_count(cursor, table_name: str) -> int:
    """Get the number of rows in a table."""
    cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
    return cursor.fetchone()[0]


def export_table_data(cursor, table_name: str, columns: list[str]) -> list[tuple]:
    """Export all rows from a table."""
    columns_str = ", ".join(f'"{c}"' for c in columns)
    cursor.execute(f"SELECT {columns_str} FROM {table_name}")
    return cursor.fetchall()


def import_table_data(
    cursor,
    table_name: str,
    columns: list[str],
    rows: list[tuple],
    dry_run: bool = False,
) -> int:
    """Import rows into a table."""
    if not rows:
        return 0

    if dry_run:
        return len(rows)

    columns_str = ", ".join(f'"{c}"' for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))

    # Use ON CONFLICT DO NOTHING to handle any existing rows
    # (allows re-running the script safely)
    # Determine the primary key for conflict handling
    pk_columns = {
        "views": "(id)",
        "view_schemas": "(id)",
        "view_versions": "(id)",
        "view_version_log": "(id)",
        "view_tags": "(id)",
        "view_tag_associations": "(view_id, tag_id)",
        "view_group_access": "(view_id, group_id)",
        "view_stars": "(user_id, view_id)",
    }

    pk = pk_columns.get(table_name, "(id)")

    insert_sql = f"""
        INSERT INTO {table_name} ({columns_str})
        VALUES ({placeholders})
        ON CONFLICT {pk} DO NOTHING
    """

    imported = 0
    for row in rows:
        try:
            cursor.execute(insert_sql, row)
            if cursor.rowcount > 0:
                imported += 1
        except Exception as e:
            print(f"    Warning: Failed to insert row: {e}")

    return imported


def migrate_table(
    source_cursor,
    target_cursor,
    table_name: str,
    dry_run: bool = False,
) -> dict:
    """Migrate a single table from source to target database."""
    result = {
        "table": table_name,
        "source_rows": 0,
        "exported": 0,
        "imported": 0,
        "skipped": False,
        "error": None,
    }

    # Check if source table exists
    if not table_exists(source_cursor, table_name):
        result["skipped"] = True
        result["error"] = "Table not found in source database"
        return result

    # Check if target table exists
    if not table_exists(target_cursor, table_name):
        result["skipped"] = True
        result["error"] = "Table not found in target database (run schema init first)"
        return result

    try:
        # Get columns from source (use source columns to handle any schema differences)
        source_columns = get_table_columns(source_cursor, table_name)
        target_columns = get_table_columns(target_cursor, table_name)

        # Use intersection of columns (handles schema differences gracefully)
        common_columns = [c for c in source_columns if c in target_columns]

        if not common_columns:
            result["error"] = "No common columns between source and target"
            return result

        # Get source row count
        result["source_rows"] = get_row_count(source_cursor, table_name)

        if result["source_rows"] == 0:
            return result

        # Export data
        rows = export_table_data(source_cursor, table_name, common_columns)
        result["exported"] = len(rows)

        # Import data
        result["imported"] = import_table_data(
            target_cursor, table_name, common_columns, rows, dry_run
        )

    except Exception as e:
        result["error"] = str(e)

    return result


def verify_migration(source_cursor, target_cursor) -> dict:
    """Verify that row counts match between databases."""
    results = {}
    for table_name in TABLES_TO_MIGRATE:
        source_count = 0
        target_count = 0

        if table_exists(source_cursor, table_name):
            source_count = get_row_count(source_cursor, table_name)

        if table_exists(target_cursor, table_name):
            target_count = get_row_count(target_cursor, table_name)

        results[table_name] = {
            "source": source_count,
            "target": target_count,
            "match": source_count == target_count,
        }

    return results


def main():
    parser = argparse.ArgumentParser(
        description="Migrate views tables from Supabase to Catalog DB"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be migrated without actually writing",
    )
    parser.add_argument(
        "--skip-verify",
        action="store_true",
        help="Skip post-migration verification",
    )
    parser.add_argument(
        "--env-file",
        default=str(PROJECT_ROOT / ".env"),
        help="Path to .env file (default: .env in project root)",
    )
    args = parser.parse_args()

    # Load environment file
    env_path = Path(args.env_file)
    if env_path.exists():
        print(f"Loading environment from: {env_path}")
        env_vars = load_env_file(env_path)
        for key, value in env_vars.items():
            os.environ.setdefault(key, value)
    else:
        print(f"Warning: .env file not found at {env_path}")

    print("\n" + "=" * 60)
    print("Views Migration: Supabase App DB -> Iceberg Catalog DB")
    print("=" * 60)

    if args.dry_run:
        print("\n[DRY RUN MODE - No changes will be made]\n")

    # Connect to both databases
    print("\nConnecting to databases...")
    try:
        source_conn = get_supabase_connection()
        source_cursor = source_conn.cursor()
        print("  Source (Supabase): Connected")
    except Exception as e:
        print(f"  Source (Supabase): FAILED - {e}")
        sys.exit(1)

    try:
        target_conn = get_catalog_connection()
        target_cursor = target_conn.cursor()
        print("  Target (Catalog): Connected")
    except Exception as e:
        print(f"  Target (Catalog): FAILED - {e}")
        source_conn.close()
        sys.exit(1)

    # Migrate tables
    print("\nMigrating tables...")
    print("-" * 60)

    all_results = []
    for table_name in TABLES_TO_MIGRATE:
        print(f"\n  {table_name}:")
        result = migrate_table(source_cursor, target_cursor, table_name, args.dry_run)
        all_results.append(result)

        if result["skipped"]:
            print(f"    SKIPPED: {result['error']}")
        elif result["error"]:
            print(f"    ERROR: {result['error']}")
        else:
            print(f"    Source rows: {result['source_rows']}")
            print(f"    Exported: {result['exported']}")
            print(f"    Imported: {result['imported']}")

    # Commit changes
    if not args.dry_run:
        target_conn.commit()
        print("\n  Changes committed to target database.")

    # Verify migration
    if not args.skip_verify and not args.dry_run:
        print("\n" + "-" * 60)
        print("Verifying migration...")
        print("-" * 60)

        verify_results = verify_migration(source_cursor, target_cursor)
        all_match = True

        for table_name, counts in verify_results.items():
            status = "OK" if counts["match"] else "MISMATCH"
            if not counts["match"]:
                all_match = False
            print(
                f"  {table_name}: source={counts['source']}, "
                f"target={counts['target']} [{status}]"
            )

        if all_match:
            print("\n  Verification PASSED - all row counts match")
        else:
            print("\n  Verification WARNING - some row counts don't match")
            print("  (This may be expected if the migration was run multiple times")
            print("   or if there were existing rows in the target)")

    # Summary
    print("\n" + "=" * 60)
    print("Migration Summary")
    print("=" * 60)

    total_exported = sum(r["exported"] for r in all_results)
    total_imported = sum(r["imported"] for r in all_results)
    tables_migrated = sum(1 for r in all_results if r["imported"] > 0)
    tables_skipped = sum(1 for r in all_results if r["skipped"])
    tables_failed = sum(1 for r in all_results if r["error"] and not r["skipped"])

    print(f"  Tables migrated: {tables_migrated}")
    print(f"  Tables skipped: {tables_skipped}")
    print(f"  Tables failed: {tables_failed}")
    print(f"  Total rows exported: {total_exported}")
    print(f"  Total rows imported: {total_imported}")

    if args.dry_run:
        print("\n[DRY RUN] No actual changes were made.")
    else:
        print("\nMigration complete!")
        print("\nNext steps:")
        print("  1. Restart the API server to use the new database")
        print("  2. Test the /views endpoints")
        print("  3. If everything works, rename/remove the old Supabase schema file:")
        print("     mv docker/supabase/init/08-views-schema.sql docker/supabase/init/08-views-schema.sql.bak")

    # Cleanup
    source_cursor.close()
    source_conn.close()
    target_cursor.close()
    target_conn.close()


if __name__ == "__main__":
    main()
