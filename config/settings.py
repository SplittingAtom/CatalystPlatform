"""Platform configuration settings."""

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal
import os


@dataclass
class S3Config:
    """S3-compatible storage configuration."""

    # NOTE: These defaults should be overridden via environment variables
    # S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY, S3_BUCKET, S3_REGION
    endpoint: str = os.getenv("S3_ENDPOINT", "http://192.168.1.5:9000")
    access_key: str = os.getenv("S3_ACCESS_KEY", "")
    secret_key: str = os.getenv("S3_SECRET_KEY", "")
    bucket: str = os.getenv("S3_BUCKET", "data")
    region: str = os.getenv("S3_REGION", "us-east-1")

    @property
    def warehouse_path(self) -> str:
        return f"s3://{self.bucket}/warehouse"


# Project root directory (where catalog.db lives)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class CatalogConfig:
    """Iceberg catalog configuration with PostgreSQL support."""

    name: str = "catalyst"
    catalog_type: str = "sql"

    # Database backend: 'sqlite' or 'postgresql'
    db_backend: str = os.getenv("CATALOG_DB_BACKEND", "sqlite")

    # SQLite settings (legacy)
    sqlite_path: str = os.getenv(
        "CATALOG_DB_PATH",
        os.path.join(PROJECT_ROOT, "catalog.db")
    )

    # PostgreSQL settings
    pg_host: str = os.getenv("CATALOG_PG_HOST", "localhost")
    pg_port: int = int(os.getenv("CATALOG_PG_PORT", "5432"))
    pg_database: str = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
    pg_user: str = os.getenv("CATALOG_PG_USER", "catalyst")
    pg_password: str = os.getenv("CATALOG_PG_PASSWORD", "")

    @property
    def database_uri(self) -> str:
        """Get the database URI based on backend type."""
        if self.db_backend == "postgresql":
            return (
                f"postgresql+psycopg2://{self.pg_user}:{self.pg_password}"
                f"@{self.pg_host}:{self.pg_port}/{self.pg_database}"
            )
        return f"sqlite:///{self.sqlite_path}"

    # Legacy property for backwards compatibility
    @property
    def database_path(self) -> str:
        return self.sqlite_path


@dataclass
class Settings:
    """Main settings container."""

    s3: S3Config = field(default_factory=S3Config)
    catalog: CatalogConfig = field(default_factory=CatalogConfig)

    @classmethod
    def from_env(cls) -> "Settings":
        """Load settings from environment variables."""
        s3 = S3Config(
            endpoint=os.getenv("S3_ENDPOINT", S3Config.endpoint),
            access_key=os.getenv("S3_ACCESS_KEY", S3Config.access_key),
            secret_key=os.getenv("S3_SECRET_KEY", S3Config.secret_key),
            bucket=os.getenv("S3_BUCKET", S3Config.bucket),
            region=os.getenv("S3_REGION", S3Config.region),
        )
        catalog = CatalogConfig(
            name=os.getenv("CATALOG_NAME", CatalogConfig.name),
            db_backend=os.getenv("CATALOG_DB_BACKEND", "sqlite"),
            sqlite_path=os.getenv("CATALOG_DB_PATH", CatalogConfig.sqlite_path),
            pg_host=os.getenv("CATALOG_PG_HOST", CatalogConfig.pg_host),
            pg_port=int(os.getenv("CATALOG_PG_PORT", str(CatalogConfig.pg_port))),
            pg_database=os.getenv("CATALOG_PG_DATABASE", CatalogConfig.pg_database),
            pg_user=os.getenv("CATALOG_PG_USER", CatalogConfig.pg_user),
            pg_password=os.getenv("CATALOG_PG_PASSWORD", CatalogConfig.pg_password),
        )
        return cls(s3=s3, catalog=catalog)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings.from_env()
