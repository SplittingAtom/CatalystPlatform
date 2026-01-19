#!/usr/bin/env python3
"""
Migrate Iceberg catalog from SQLite to PostgreSQL.

Usage:
    python migrate-sqlite-to-postgres.py \
        --sqlite-path /path/to/catalog.db \
        --pg-host localhost \
        --pg-port 5432 \
        --pg-database iceberg_catalog \
        --pg-user catalyst \
        --pg-password catalyst_secret
"""

import argparse
import sqlite3
import psycopg2
from psycopg2.extras import execute_batch


def migrate_catalog(
    sqlite_path: str,
    pg_host: str,
    pg_port: int,
    pg_database: str,
    pg_user: str,
    pg_password: str,
    catalog_name: str = "catalyst"
):
    """Migrate Iceberg catalog from SQLite to PostgreSQL."""

    # Connect to SQLite
    print(f"Connecting to SQLite: {sqlite_path}")
    sqlite_conn = sqlite3.connect(sqlite_path)
    sqlite_conn.row_factory = sqlite3.Row
    sqlite_cursor = sqlite_conn.cursor()

    # Connect to PostgreSQL
    print(f"Connecting to PostgreSQL: {pg_host}:{pg_port}/{pg_database}")
    pg_conn = psycopg2.connect(
        host=pg_host,
        port=pg_port,
        database=pg_database,
        user=pg_user,
        password=pg_password
    )
    pg_cursor = pg_conn.cursor()

    try:
        # Migrate namespace properties
        print("Migrating namespace properties...")
        sqlite_cursor.execute(
            "SELECT catalog_name, namespace, property_key, property_value "
            "FROM iceberg_namespace_properties"
        )
        namespace_rows = sqlite_cursor.fetchall()

        if namespace_rows:
            execute_batch(
                pg_cursor,
                """
                INSERT INTO iceberg_namespace_properties
                (catalog_name, namespace, property_key, property_value)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (catalog_name, namespace, property_key)
                DO UPDATE SET property_value = EXCLUDED.property_value
                """,
                [(row['catalog_name'], row['namespace'],
                  row['property_key'], row['property_value'])
                 for row in namespace_rows]
            )
            print(f"  Migrated {len(namespace_rows)} namespace properties")

        # Migrate tables
        print("Migrating table registrations...")
        sqlite_cursor.execute(
            "SELECT catalog_name, table_namespace, table_name, "
            "metadata_location, previous_metadata_location "
            "FROM iceberg_tables"
        )
        table_rows = sqlite_cursor.fetchall()

        if table_rows:
            execute_batch(
                pg_cursor,
                """
                INSERT INTO iceberg_tables
                (catalog_name, table_namespace, table_name,
                 metadata_location, previous_metadata_location)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (catalog_name, table_namespace, table_name)
                DO UPDATE SET
                    metadata_location = EXCLUDED.metadata_location,
                    previous_metadata_location = EXCLUDED.previous_metadata_location
                """,
                [(row['catalog_name'], row['table_namespace'], row['table_name'],
                  row['metadata_location'], row['previous_metadata_location'])
                 for row in table_rows]
            )
            print(f"  Migrated {len(table_rows)} table registrations")

        # Commit changes
        pg_conn.commit()
        print("Migration completed successfully!")

        # Print summary
        pg_cursor.execute("SELECT COUNT(*) FROM iceberg_namespace_properties")
        ns_count = pg_cursor.fetchone()[0]
        pg_cursor.execute("SELECT COUNT(*) FROM iceberg_tables")
        table_count = pg_cursor.fetchone()[0]

        print(f"\nPostgreSQL catalog summary:")
        print(f"  Namespace properties: {ns_count}")
        print(f"  Tables: {table_count}")

    except Exception as e:
        pg_conn.rollback()
        print(f"Migration failed: {e}")
        raise
    finally:
        sqlite_conn.close()
        pg_conn.close()


def main():
    parser = argparse.ArgumentParser(
        description="Migrate Iceberg catalog from SQLite to PostgreSQL"
    )
    parser.add_argument(
        "--sqlite-path",
        required=True,
        help="Path to SQLite catalog database"
    )
    parser.add_argument("--pg-host", default="localhost")
    parser.add_argument("--pg-port", type=int, default=5432)
    parser.add_argument("--pg-database", default="iceberg_catalog")
    parser.add_argument("--pg-user", default="catalyst")
    parser.add_argument("--pg-password", required=True)
    parser.add_argument("--catalog-name", default="catalyst")

    args = parser.parse_args()

    migrate_catalog(
        sqlite_path=args.sqlite_path,
        pg_host=args.pg_host,
        pg_port=args.pg_port,
        pg_database=args.pg_database,
        pg_user=args.pg_user,
        pg_password=args.pg_password,
        catalog_name=args.catalog_name
    )


if __name__ == "__main__":
    main()
