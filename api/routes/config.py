"""Configuration API routes."""

import os
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/config", tags=["Configuration"])


class S3ConfigRequest(BaseModel):
    """S3 configuration request model."""
    endpoint: str
    access_key: str
    secret_key: Optional[str] = None  # None means use existing value
    bucket: str
    region: str


class S3ConfigResponse(BaseModel):
    """S3 configuration response model (masks secret)."""
    endpoint: str
    access_key: str
    secret_key: str  # Will be masked
    bucket: str
    region: str


class CatalogConfigResponse(BaseModel):
    """Catalog configuration response model."""
    name: str
    db_backend: str  # 'sqlite' or 'postgresql'
    # SQLite settings
    db_path: Optional[str] = None
    # PostgreSQL settings
    pg_host: Optional[str] = None
    pg_port: Optional[int] = None
    pg_database: Optional[str] = None
    pg_user: Optional[str] = None


class ConfigResponse(BaseModel):
    """Full configuration response."""
    s3: S3ConfigResponse
    catalog: CatalogConfigResponse


class TestConnectionResponse(BaseModel):
    """Connection test response."""
    success: bool
    error: Optional[str] = None
    details: Optional[dict] = None


def _mask_secret(value: str) -> str:
    """Mask a secret value, showing only last 4 chars."""
    if not value:
        return ""
    if len(value) <= 4:
        return "****"
    return "****" + value[-4:]


@router.get("", response_model=ConfigResponse)
def get_config():
    """Get current configuration (secrets are masked)."""
    # Read from environment variables
    s3_config = S3ConfigResponse(
        endpoint=os.getenv("S3_ENDPOINT", "http://192.168.1.5:9000"),
        access_key=os.getenv("S3_ACCESS_KEY", ""),
        secret_key=_mask_secret(os.getenv("S3_SECRET_KEY", "")),
        bucket=os.getenv("S3_BUCKET", "data"),
        region=os.getenv("S3_REGION", "us-east-1"),
    )

    db_backend = os.getenv("CATALOG_DB_BACKEND", "sqlite")

    catalog_config = CatalogConfigResponse(
        name=os.getenv("CATALOG_NAME", "catalyst"),
        db_backend=db_backend,
        # SQLite settings
        db_path=os.getenv("CATALOG_DB_PATH") if db_backend == "sqlite" else None,
        # PostgreSQL settings
        pg_host=os.getenv("CATALOG_PG_HOST") if db_backend == "postgresql" else None,
        pg_port=int(os.getenv("CATALOG_PG_PORT", "5432")) if db_backend == "postgresql" else None,
        pg_database=os.getenv("CATALOG_PG_DATABASE") if db_backend == "postgresql" else None,
        pg_user=os.getenv("CATALOG_PG_USER") if db_backend == "postgresql" else None,
    )

    return ConfigResponse(s3=s3_config, catalog=catalog_config)


@router.put("/s3")
def update_s3_config(config: S3ConfigRequest):
    """
    Update S3 configuration.

    Note: This updates environment variables for the current process.
    For persistent changes, update the .env file and restart the server.
    """
    # Use provided secret_key or keep existing env var
    secret_key = config.secret_key if config.secret_key else os.getenv("S3_SECRET_KEY", "")

    # Update environment variables
    os.environ["S3_ENDPOINT"] = config.endpoint
    os.environ["S3_ACCESS_KEY"] = config.access_key
    os.environ["S3_SECRET_KEY"] = secret_key
    os.environ["S3_BUCKET"] = config.bucket
    os.environ["S3_REGION"] = config.region

    # Also write to .env file for persistence
    env_file = "/home/ansible/projects/catalyst/.env"
    env_lines = []

    # Read existing env file if it exists
    try:
        with open(env_file, "r") as f:
            env_lines = f.readlines()
    except FileNotFoundError:
        pass

    # Update or add S3 variables
    s3_vars = {
        "S3_ENDPOINT": config.endpoint,
        "S3_ACCESS_KEY": config.access_key,
        "S3_SECRET_KEY": secret_key,
        "S3_BUCKET": config.bucket,
        "S3_REGION": config.region,
    }

    # Parse existing lines and update
    existing_keys = set()
    new_lines = []
    for line in env_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            key = stripped.split("=")[0] if "=" in stripped else None
            if key in s3_vars:
                new_lines.append(f"{key}={s3_vars[key]}\n")
                existing_keys.add(key)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    # Add any missing S3 variables
    for key, value in s3_vars.items():
        if key not in existing_keys:
            new_lines.append(f"{key}={value}\n")

    # Write back
    with open(env_file, "w") as f:
        f.writelines(new_lines)

    return {
        "success": True,
        "message": "S3 configuration updated. Restart API server to apply changes.",
    }


@router.post("/s3/test", response_model=TestConnectionResponse)
def test_s3_connection(config: S3ConfigRequest):
    """Test S3 connection with provided credentials."""
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import ClientError

        # Use provided secret_key or fall back to existing env var
        secret_key = config.secret_key if config.secret_key else os.getenv("S3_SECRET_KEY", "")

        s3_client = boto3.client(
            "s3",
            endpoint_url=config.endpoint,
            aws_access_key_id=config.access_key,
            aws_secret_access_key=secret_key,
            region_name=config.region,
            config=Config(signature_version="s3v4"),
        )

        # Try to list buckets or head the bucket
        try:
            s3_client.head_bucket(Bucket=config.bucket)
            return TestConnectionResponse(
                success=True,
                details={"bucket": config.bucket, "endpoint": config.endpoint}
            )
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "Unknown")
            if error_code == "404":
                return TestConnectionResponse(
                    success=False,
                    error=f"Bucket '{config.bucket}' not found"
                )
            elif error_code == "403":
                return TestConnectionResponse(
                    success=False,
                    error="Access denied. Check your credentials."
                )
            else:
                return TestConnectionResponse(
                    success=False,
                    error=f"S3 error: {error_code}"
                )

    except ImportError:
        return TestConnectionResponse(
            success=False,
            error="boto3 not installed"
        )
    except Exception as e:
        return TestConnectionResponse(
            success=False,
            error=str(e)
        )


@router.get("/postgres/status", response_model=TestConnectionResponse)
def get_postgres_status():
    """Check PostgreSQL connection status."""
    db_backend = os.getenv("CATALOG_DB_BACKEND", "sqlite")

    if db_backend != "postgresql":
        return TestConnectionResponse(
            success=False,
            error="PostgreSQL is not configured as the catalog backend"
        )

    try:
        import psycopg2

        host = os.getenv("CATALOG_PG_HOST", "localhost")
        port = int(os.getenv("CATALOG_PG_PORT", "5432"))
        database = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
        user = os.getenv("CATALOG_PG_USER", "catalyst")
        password = os.getenv("CATALOG_PG_PASSWORD", "")

        conn = psycopg2.connect(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            connect_timeout=5
        )
        conn.close()

        return TestConnectionResponse(
            success=True,
            details={"host": host, "port": port, "database": database}
        )

    except ImportError:
        return TestConnectionResponse(
            success=False,
            error="psycopg2 not installed"
        )
    except Exception as e:
        return TestConnectionResponse(
            success=False,
            error=str(e)
        )


@router.get("/env")
def get_environment_variables():
    """Get all Catalyst-related environment variables (for debugging)."""
    env_vars = {}
    prefixes = ["S3_", "CATALOG_", "POLARS_"]

    for key, value in os.environ.items():
        for prefix in prefixes:
            if key.startswith(prefix):
                # Mask sensitive values
                if "SECRET" in key or "KEY" in key:
                    env_vars[key] = _mask_secret(value)
                else:
                    env_vars[key] = value
                break

    return {"environment": env_vars}
