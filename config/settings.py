"""Platform configuration settings."""

from dataclasses import dataclass, field
from functools import lru_cache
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
    """Iceberg catalog configuration."""

    name: str = "catalyst"
    catalog_type: str = "sql"
    database_path: str = os.path.join(PROJECT_ROOT, "catalog.db")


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
            database_path=os.getenv("CATALOG_DB_PATH", CatalogConfig.database_path),
        )
        return cls(s3=s3, catalog=catalog)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings.from_env()
