#!/usr/bin/env python3
"""Verify catalog migration by comparing SQLite and PostgreSQL data."""

import argparse
import sqlite3
import psycopg2


def verify_migration(sqlite_path: str, pg_conn_params: dict):
    """Compare SQLite and PostgreSQL catalog contents."""

    sqlite_conn = sqlite3.connect(sqlite_path)
    pg_conn = psycopg2.connect(**pg_conn_params)

    try:
        sqlite_cursor = sqlite_conn.cursor()
        pg_cursor = pg_conn.cursor()

        # Compare table counts
        sqlite_cursor.execute("SELECT COUNT(*) FROM iceberg_tables")
        sqlite_tables = sqlite_cursor.fetchone()[0]

        pg_cursor.execute("SELECT COUNT(*) FROM iceberg_tables")
        pg_tables = pg_cursor.fetchone()[0]

        print(f"Tables: SQLite={sqlite_tables}, PostgreSQL={pg_tables}")

        # Compare namespace counts
        sqlite_cursor.execute(
            "SELECT COUNT(DISTINCT namespace) FROM iceberg_namespace_properties"
        )
        sqlite_ns = sqlite_cursor.fetchone()[0]

        pg_cursor.execute(
            "SELECT COUNT(DISTINCT namespace) FROM iceberg_namespace_properties"
        )
        pg_ns = pg_cursor.fetchone()[0]

        print(f"Namespaces: SQLite={sqlite_ns}, PostgreSQL={pg_ns}")

        if sqlite_tables == pg_tables and sqlite_ns == pg_ns:
            print("\nVerification PASSED: Counts match")
            return True
        else:
            print("\nVerification FAILED: Counts do not match")
            return False

    finally:
        sqlite_conn.close()
        pg_conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite-path", required=True)
    parser.add_argument("--pg-host", default="localhost")
    parser.add_argument("--pg-port", type=int, default=5432)
    parser.add_argument("--pg-database", default="iceberg_catalog")
    parser.add_argument("--pg-user", default="catalyst")
    parser.add_argument("--pg-password", required=True)

    args = parser.parse_args()

    verify_migration(
        args.sqlite_path,
        {
            "host": args.pg_host,
            "port": args.pg_port,
            "database": args.pg_database,
            "user": args.pg_user,
            "password": args.pg_password
        }
    )
