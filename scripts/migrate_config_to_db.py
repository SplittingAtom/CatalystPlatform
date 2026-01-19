#!/usr/bin/env python3
"""
Migration script to populate database configuration from .env file.

This script reads configuration values from environment variables (loaded from .env)
and creates corresponding entries in the app_config database table.

Usage:
    python scripts/migrate_config_to_db.py [--environment ENVIRONMENT] [--dry-run]

Options:
    --environment   Target environment (default: production)
    --dry-run       Show what would be migrated without actually writing

Requirements:
    - PostgreSQL database must be running and accessible
    - Environment variables CATALOG_PG_* must be configured
    - psycopg2 must be installed
"""

import argparse
import json
import os
import sys
from datetime import datetime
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


# Configuration keys to migrate from .env
CONFIG_MAPPINGS = {
    # S3 Configuration
    "s3.endpoint": {
        "env_key": "S3_ENDPOINT",
        "description": "S3-compatible storage endpoint URL",
        "is_secret": False,
    },
    "s3.access_key": {
        "env_key": "S3_ACCESS_KEY",
        "description": "S3 access key ID",
        "is_secret": True,
    },
    "s3.secret_key": {
        "env_key": "S3_SECRET_KEY",
        "description": "S3 secret access key",
        "is_secret": True,
    },
    "s3.bucket": {
        "env_key": "S3_BUCKET",
        "description": "S3 bucket name for data storage",
        "is_secret": False,
    },
    "s3.region": {
        "env_key": "S3_REGION",
        "description": "S3 region",
        "is_secret": False,
    },
    # Catalog Configuration
    "catalog.name": {
        "env_key": "CATALOG_NAME",
        "description": "Iceberg catalog name",
        "is_secret": False,
    },
    "catalog.db_backend": {
        "env_key": "CATALOG_DB_BACKEND",
        "description": "Catalog database backend (sqlite or postgresql)",
        "is_secret": False,
    },
    "catalog.db_path": {
        "env_key": "CATALOG_DB_PATH",
        "description": "SQLite database path (when using sqlite backend)",
        "is_secret": False,
    },
    "catalog.pg_host": {
        "env_key": "CATALOG_PG_HOST",
        "description": "PostgreSQL host (when using postgresql backend)",
        "is_secret": False,
    },
    "catalog.pg_port": {
        "env_key": "CATALOG_PG_PORT",
        "description": "PostgreSQL port (when using postgresql backend)",
        "is_secret": False,
    },
    "catalog.pg_database": {
        "env_key": "CATALOG_PG_DATABASE",
        "description": "PostgreSQL database name",
        "is_secret": False,
    },
    "catalog.pg_user": {
        "env_key": "CATALOG_PG_USER",
        "description": "PostgreSQL username",
        "is_secret": False,
    },
    "catalog.pg_password": {
        "env_key": "CATALOG_PG_PASSWORD",
        "description": "PostgreSQL password",
        "is_secret": True,
    },
}


def get_db_connection():
    """Create database connection using environment variables."""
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


def config_exists(cursor, config_key: str, environment: str) -> bool:
    """Check if a configuration already exists in the database."""
    cursor.execute(
        "SELECT 1 FROM app_config WHERE config_key = %s AND environment = %s",
        (config_key, environment),
    )
    return cursor.fetchone() is not None


def insert_config(
    cursor,
    config_key: str,
    value: str,
    environment: str,
    description: str,
    is_secret: bool,
) -> None:
    """Insert a configuration entry into the database."""
    # Try to parse as JSON, otherwise store as string
    try:
        json_value = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        json_value = value

    cursor.execute(
        """
        INSERT INTO app_config (config_key, config_value, environment, description, is_secret)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (config_key, json.dumps(json_value), environment, description, is_secret),
    )


def insert_history(
    cursor,
    config_key: str,
    value: str,
    environment: str,
) -> None:
    """Insert a history entry for the initial migration."""
    try:
        json_value = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        json_value = value

    cursor.execute(
        """
        INSERT INTO config_history (config_key, config_value, version, environment, change_type, changed_by, change_reason)
        VALUES (%s, %s, 1, %s, 'create', 'migration_script', 'Initial migration from .env file')
        """,
        (config_key, json.dumps(json_value), environment),
    )


def main():
    parser = argparse.ArgumentParser(
        description="Migrate configuration from .env to database"
    )
    parser.add_argument(
        "--environment",
        default="production",
        help="Target environment (default: production)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be migrated without actually writing",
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
        # Also set them in os.environ for database connection
        for key, value in env_vars.items():
            os.environ.setdefault(key, value)
    else:
        print(f"Warning: .env file not found at {env_path}")
        env_vars = {}

    # Prepare configurations to migrate
    configs_to_migrate = []
    for config_key, mapping in CONFIG_MAPPINGS.items():
        env_key = mapping["env_key"]
        value = os.getenv(env_key)
        if value:
            configs_to_migrate.append({
                "config_key": config_key,
                "value": value,
                "description": mapping["description"],
                "is_secret": mapping["is_secret"],
            })

    if not configs_to_migrate:
        print("No configurations found to migrate.")
        return

    print(f"\nConfigurations to migrate to '{args.environment}' environment:")
    print("-" * 60)
    for cfg in configs_to_migrate:
        display_value = "********" if cfg["is_secret"] else cfg["value"][:50] + ("..." if len(cfg["value"]) > 50 else "")
        secret_marker = " (secret)" if cfg["is_secret"] else ""
        print(f"  {cfg['config_key']}: {display_value}{secret_marker}")

    if args.dry_run:
        print("\n[DRY RUN] No changes made to database.")
        return

    # Connect to database and migrate
    print("\nConnecting to database...")
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        print("Connected successfully.")
    except Exception as e:
        print(f"Error connecting to database: {e}")
        sys.exit(1)

    # Migrate configurations
    migrated = 0
    skipped = 0
    for cfg in configs_to_migrate:
        if config_exists(cursor, cfg["config_key"], args.environment):
            print(f"  SKIP: {cfg['config_key']} (already exists)")
            skipped += 1
        else:
            insert_config(
                cursor,
                cfg["config_key"],
                cfg["value"],
                args.environment,
                cfg["description"],
                cfg["is_secret"],
            )
            insert_history(
                cursor,
                cfg["config_key"],
                cfg["value"],
                args.environment,
            )
            print(f"  MIGRATED: {cfg['config_key']}")
            migrated += 1

    conn.commit()
    cursor.close()
    conn.close()

    print(f"\nMigration complete: {migrated} migrated, {skipped} skipped")
    print("Configurations are now stored in the database and can be managed via the API.")


if __name__ == "__main__":
    main()
