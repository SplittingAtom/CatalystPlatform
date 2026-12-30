"""Datalake configuration settings with hybrid DB/env loading."""

import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
from typing import Any, Optional

logger = logging.getLogger(__name__)


class ConfigSource(Enum):
    """Indicates where a configuration value was loaded from."""

    DATABASE = "database"
    ENVIRONMENT = "environment"
    DEFAULT = "default"
    CACHE = "cache"


@dataclass
class ConfigValue:
    """Configuration value with source tracking."""

    value: Any
    source: ConfigSource
    key: str
    env_var: Optional[str] = None
    cached_at: Optional[float] = None

    def to_dict(self) -> dict:
        """Convert to dictionary for API responses."""
        return {
            "value": self.value,
            "source": self.source.value,
            "key": self.key,
            "env_var": self.env_var,
            "cached": self.cached_at is not None,
        }


@dataclass
class S3Config:
    """S3-compatible storage configuration (fallback/default).

    NOTE: S3 bucket configuration is stored in the database (storage_buckets table).
    These settings are used as fallback for initial setup or legacy compatibility.
    For multi-bucket setups with tier-based routing, configure via the database.
    """

    # Fallback S3 configuration - used when no buckets in database
    endpoint: str = os.getenv("S3_ENDPOINT", "http://localhost:9000")
    access_key: str = os.getenv("S3_ACCESS_KEY", "minioadmin")
    secret_key: str = os.getenv("S3_SECRET_KEY", "minioadmin")
    bucket: str = os.getenv("S3_BUCKET", "data")
    region: str = os.getenv("S3_REGION", "us-east-1")

    @property
    def warehouse_path(self) -> str:
        return f"s3://{self.bucket}/warehouse"


# Project root directory
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class PlatformConfig:
    """Platform-wide configuration."""

    # Base URL/IP for the Catalyst platform (used for CORS, Prometheus, etc.)
    # This should be the IP or hostname where Catalyst is accessible
    platform_url: str = os.getenv("PLATFORM_URL", "192.168.1.18")

    @property
    def api_url(self) -> str:
        """Get the full API URL."""
        return f"http://{self.platform_url}:8000"

    @property
    def ui_url(self) -> str:
        """Get the full UI URL."""
        return f"http://{self.platform_url}:3000"

    @property
    def auth_url(self) -> str:
        """Get the full Supabase Auth URL."""
        return f"http://{self.platform_url}:9999"


@dataclass
class CorsConfig:
    """CORS configuration for the API server."""

    # Allowed origins - comma-separated list or "*" for development only
    # Example: "http://localhost:3000,http://192.168.1.18:3000"
    allowed_origins: str = os.getenv("CORS_ALLOWED_ORIGINS", "")

    # Whether to allow credentials (cookies, authorization headers)
    allow_credentials: bool = os.getenv("CORS_ALLOW_CREDENTIALS", "true").lower() == "true"

    @property
    def origins_list(self) -> list[str]:
        """Get list of allowed origins.

        When allow_credentials is True, wildcard origins ("*") are rejected
        per the CORS specification and explicit origins are used instead.
        """
        platform_url = os.getenv("PLATFORM_URL", "192.168.1.18")
        default_origins = [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            f"http://{platform_url}:3000",
        ]

        if not self.allowed_origins:
            return default_origins

        if self.allowed_origins == "*":
            if self.allow_credentials:
                logger.warning(
                    "CORS: Wildcard origins ('*') are not allowed when credentials "
                    "are enabled. Falling back to default origins: %s. "
                    "Set CORS_ALLOWED_ORIGINS to explicit origins or set "
                    "CORS_ALLOW_CREDENTIALS=false to use wildcard.",
                    default_origins,
                )
                return default_origins
            return ["*"]

        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]


@dataclass
class AuthConfig:
    """Authentication configuration with Supabase support.

    Note: The 'enabled' state is controlled by the 'auth_enabled' feature flag
    in the database. Use is_auth_enabled() to check if auth is enabled.
    """

    # Supabase configuration (uses PLATFORM_URL as default base)
    supabase_url: str = os.getenv(
        "SUPABASE_URL", f"http://{os.getenv('PLATFORM_URL', '192.168.1.18')}:9999"
    )
    supabase_anon_key: str = os.getenv("SUPABASE_ANON_KEY", "")
    supabase_service_key: str = os.getenv("SUPABASE_SERVICE_KEY", "")
    supabase_jwt_secret: str = os.getenv("SUPABASE_JWT_SECRET", "")

    # Identity provider implementation behind core.identity (CAT-196).
    # Unknown values raise at first use; "supabase" is the only one today.
    identity_provider: str = os.getenv("IDENTITY_PROVIDER", "supabase")

    # Session configuration
    session_lifetime_seconds: int = int(os.getenv("AUTH_SESSION_LIFETIME", "3600"))
    refresh_token_lifetime_seconds: int = int(os.getenv("AUTH_REFRESH_LIFETIME", "604800"))

    # API key configuration
    api_key_prefix: str = os.getenv("AUTH_API_KEY_PREFIX", "sk_live_")

    # In-process TTL (seconds) for POSITIVE auth resolutions in the middleware:
    # resolved JWT users and verified API keys. Caching these avoids re-running
    # the per-request user-resolution DB queries (+ bcrypt for keys) that saturate
    # the DB pool under load (C0-F4). The JWT signature/expiry is ALWAYS re-verified
    # every request — only the DB lookup is cached — and negative results are never
    # cached.
    #
    # SECURITY: the TTL is the sole, guaranteed bound on authz staleness. Within one
    # TTL window a role/permission change, a user deactivation, or a key revocation
    # is not yet seen (the cached identity is used). The cache is per pod/worker, so
    # there is no global invalidation — do NOT rely on invalidate_auth_caches() for
    # revocation. Therefore keep this SHORT. Set to 0 to disable auth caching.
    resolved_cache_ttl: float = float(os.getenv("AUTH_RESOLVED_CACHE_TTL", "30.0"))
    resolved_cache_max_entries: int = int(os.getenv("AUTH_RESOLVED_CACHE_MAX", "10000"))

    # Webhook secret for Supabase password change notifications
    # Set AUTH_WEBHOOK_SECRET to enable webhook signature verification
    webhook_secret: str = os.getenv("AUTH_WEBHOOK_SECRET", "")

    @property
    def enabled(self) -> bool:
        """Check if auth is enabled via feature flag.

        This is a computed property that checks the database feature flag.
        For performance, use is_auth_enabled() directly instead.
        """
        # Import here to avoid circular dependency
        # This property is for backward compatibility
        return is_auth_enabled()

    def validate_jwt_secret(self) -> bool:
        """Validate that JWT secret is properly configured.

        Returns:
            True if valid, False otherwise.

        Raises:
            ValueError: If auth is enabled but JWT secret is not configured.
        """
        if not self.supabase_jwt_secret:
            logger.warning("SUPABASE_JWT_SECRET not configured")
            return False
        if len(self.supabase_jwt_secret) < 32:
            logger.warning("SUPABASE_JWT_SECRET should be at least 32 characters")
            return False
        # Warn about placeholder values
        if "your-super-secret" in self.supabase_jwt_secret.lower():
            logger.warning("SUPABASE_JWT_SECRET appears to be a placeholder value")
            return False
        return True


@dataclass
class CatalogConfig:
    """Iceberg catalog configuration with PostgreSQL."""

    name: str = "catalyst"
    catalog_type: str = "sql"

    # Format version applied when createTable omits format-version.
    # v3 creation additionally requires the iceberg_v3_writes feature flag
    # (and PyIceberg support — see docs/iceberg-v3-upgrade-spec.md).
    default_format_version: int = int(
        os.getenv("ICEBERG_DEFAULT_FORMAT_VERSION", "2")
    )

    # PostgreSQL settings
    pg_host: str = os.getenv("CATALOG_PG_HOST", "localhost")
    pg_port: int = int(os.getenv("CATALOG_PG_PORT", "5432"))
    pg_database: str = os.getenv("CATALOG_PG_DATABASE", "iceberg_catalog")
    pg_user: str = os.getenv("CATALOG_PG_USER", "catalyst")
    pg_password: str = os.getenv("CATALOG_PG_PASSWORD", "")

    @property
    def database_uri(self) -> str:
        """Get the PostgreSQL database URI."""
        return (
            f"postgresql+psycopg2://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_database}"
        )


@dataclass
class AppDbConfig:
    """Application database configuration (Supabase PostgreSQL).

    This database holds config, auth, BI, and gists tables.
    Separate from the Iceberg catalog database.
    """

    pg_host: str = os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost"))
    pg_port: int = int(os.getenv("APP_DB_PORT", os.getenv("SUPABASE_DB_PORT", "5433")))
    pg_database: str = os.getenv("APP_DB_DATABASE", "supabase")
    pg_user: str = os.getenv("APP_DB_USER", "supabase")
    pg_password: str = os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", ""))

    @property
    def database_uri(self) -> str:
        """Get the PostgreSQL database URI."""
        return (
            f"postgresql://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_database}"
        )

    @property
    def database_uri_psycopg2(self) -> str:
        """Get the PostgreSQL database URI for psycopg2."""
        return (
            f"postgresql+psycopg2://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_database}"
        )


@dataclass
class DuckDBConfig:
    """DuckDB query engine configuration.

    Controls memory usage and query result limits to prevent out-of-memory issues.
    """

    # Maximum memory limit for DuckDB (e.g., "4GB", "8GB", "16GB")
    # Set to a fraction of available system RAM to prevent OOM
    memory_limit: str = os.getenv("DUCKDB_MEMORY_LIMIT", "4GB")

    # Maximum number of threads DuckDB can use (0 = auto-detect)
    threads: int = int(os.getenv("DUCKDB_THREADS", "0"))

    # Maximum number of rows to return from a query (safety limit)
    # Set to 0 to disable (use with caution)
    max_result_rows: int = int(os.getenv("DUCKDB_MAX_RESULT_ROWS", "1000000"))

    # Most rows one CTAS or scheduled query job may write (CAT-319). The source
    # result is held in memory, so this protects the pod. Above it the write
    # fails and nothing is stored; it is never truncated. 0 disables the limit.
    ctas_max_rows: int = int(os.getenv("CTAS_MAX_ROWS", "1000000"))

    # Enable query progress tracking
    enable_progress_bar: bool = os.getenv("DUCKDB_PROGRESS_BAR", "false").lower() == "true"

    # Temporary directory for DuckDB spill-to-disk
    temp_directory: str = os.getenv("DUCKDB_TEMP_DIR", "/tmp/duckdb")

    # Stream large single-table scans through DuckDB via a PyIceberg Arrow
    # batch reader instead of materializing the whole table into Arrow first
    # (C2-P2-T2 / ↔CAT-92). Bounds peak memory for aggregate queries over huge
    # tables (e.g. 60M-row lineitem) so the input scan never fully resides in
    # the pod — DuckDB pulls RecordBatches lazily. Only engages for queries that
    # reference exactly one non-fusion Iceberg table exactly once (single-pass
    # safe). Set to "false" to force the legacy full-materialization path.
    streaming_enabled: bool = os.getenv("DUCKDB_STREAMING", "true").lower() == "true"


@dataclass
class WorkerConfig:
    """Worker and connection pool configuration for scalability.

    These settings control how the API server handles concurrent requests
    and manages database connections.
    """

    # Connection pool settings
    pool_enabled: bool = os.getenv("DB_POOL_ENABLED", "true").lower() == "true"
    pool_min_connections: int = int(os.getenv("DB_POOL_MIN", "2"))
    pool_max_connections: int = int(os.getenv("DB_POOL_MAX", "10"))
    pool_acquisition_timeout: float = float(os.getenv("DB_POOL_TIMEOUT", "30.0"))

    # Request timeout settings (seconds)
    timeout_enabled: bool = os.getenv("REQUEST_TIMEOUT_ENABLED", "true").lower() == "true"
    default_timeout: float = float(os.getenv("REQUEST_TIMEOUT", "30.0"))
    query_timeout: float = float(os.getenv("QUERY_TIMEOUT", "120.0"))
    ingestion_timeout: float = float(os.getenv("INGESTION_TIMEOUT", "300.0"))
    function_timeout: float = float(os.getenv("FUNCTION_TIMEOUT", "60.0"))

    # Thread pool settings for async operations
    query_thread_pool_size: int = int(os.getenv("QUERY_THREAD_POOL_SIZE", "4"))
    catalog_thread_pool_size: int = int(os.getenv("CATALOG_THREAD_POOL_SIZE", "4"))

    # In-process TTL (seconds) for slowly-changing query hot-path metadata
    # (available views, fusion identifiers). Caching these avoids a fresh DB
    # connection per query — the main relief for DB-pool saturation (C0-F4).
    # Set to 0 to disable caching (always re-fetch).
    query_metadata_cache_ttl: float = float(os.getenv("QUERY_METADATA_CACHE_TTL", "30.0"))

    # In-process TTL (seconds) for loaded Iceberg table objects on READ paths
    # (get_table(..., use_cache=True)). Loading a table does 2 DB queries + a
    # pyiceberg load_table that reads metadata.json from S3/MinIO; under load these
    # slow reads saturate the request threadpool and stall the whole pod (C0-F4).
    # READ-ONLY: writers never use the cache (use_cache defaults False); writes
    # invalidate. Bounded staleness (a new snapshot is seen within the TTL, or
    # immediately on same-instance write). Set to 0 to disable. Keep SHORT.
    catalog_table_cache_ttl: float = float(os.getenv("CATALOG_TABLE_CACHE_TTL", "30.0"))
    catalog_table_cache_max: int = int(os.getenv("CATALOG_TABLE_CACHE_MAX", "2000"))


@dataclass
class ValkeyConfig:
    """Valkey (Redis-compatible) configuration for distributed state.

    Valkey is used for rate limiting, session storage, caching, and circuit breakers.
    It's protocol-compatible with Redis, so redis-py library is used.
    """

    # Connection settings
    host: str = os.getenv("VALKEY_HOST", "localhost")
    port: int = int(os.getenv("VALKEY_PORT", "6379"))
    db: int = int(os.getenv("VALKEY_DB", "0"))
    password: str = os.getenv("VALKEY_PASSWORD", "")
    max_connections: int = int(os.getenv("VALKEY_MAX_CONNECTIONS", "20"))

    # Feature toggles (allows gradual rollout)
    enabled: bool = os.getenv("VALKEY_ENABLED", "true").lower() == "true"
    rate_limit_enabled: bool = os.getenv("VALKEY_RATE_LIMIT_ENABLED", "true").lower() == "true"
    session_enabled: bool = os.getenv("VALKEY_SESSION_ENABLED", "false").lower() == "true"
    cache_enabled: bool = os.getenv("VALKEY_CACHE_ENABLED", "false").lower() == "true"
    circuit_breaker_enabled: bool = os.getenv("VALKEY_CIRCUIT_BREAKER_ENABLED", "true").lower() == "true"

    # TTL settings (seconds)
    session_ttl: int = int(os.getenv("VALKEY_SESSION_TTL", "1800"))  # 30 minutes
    cache_ttl: int = int(os.getenv("VALKEY_CACHE_TTL", "300"))  # 5 minutes
    rate_limit_window: int = int(os.getenv("VALKEY_RATE_LIMIT_WINDOW", "60"))  # 1 minute


@dataclass
class SchedulerConfig:
    """Scheduler background execution configuration."""

    # Whether scheduler background execution is enabled
    enabled: bool = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"

    # Seconds between cron checks (how often to poll for due jobs)
    check_interval: int = int(os.getenv("SCHEDULER_CHECK_INTERVAL", "60"))

    # Number of worker processes for Dramatiq
    worker_processes: int = int(os.getenv("SCHEDULER_WORKER_PROCESSES", "2"))

    # Threads per worker for Dramatiq
    worker_threads: int = int(os.getenv("SCHEDULER_WORKER_THREADS", "10"))

    # Default job timeout in seconds
    default_timeout: int = int(os.getenv("SCHEDULER_DEFAULT_TIMEOUT", "3600"))

    # Default max retries for failed jobs
    max_retries: int = int(os.getenv("SCHEDULER_MAX_RETRIES", "3"))

    # Minimum backoff time in milliseconds for retries
    min_backoff_ms: int = int(os.getenv("SCHEDULER_MIN_BACKOFF_MS", "1000"))

    # Maximum backoff time in milliseconds for retries
    max_backoff_ms: int = int(os.getenv("SCHEDULER_MAX_BACKOFF_MS", "300000"))


@dataclass
class FlightConfig:
    """Arrow Flight server configuration (Python).

    Arrow Flight provides high-performance, columnar data transfer for large
    datasets. It runs alongside the REST API on a separate gRPC port.
    """

    # Whether Flight server is enabled
    enabled: bool = os.getenv("FLIGHT_ENABLED", "true").lower() == "true"

    # gRPC port for Flight server
    port: int = int(os.getenv("FLIGHT_PORT", "8815"))

    # Host to bind to (0.0.0.0 for all interfaces)
    host: str = os.getenv("FLIGHT_HOST", "0.0.0.0")

    # Batch size for streaming results (number of rows per batch)
    batch_size: int = int(os.getenv("FLIGHT_BATCH_SIZE", "10000"))

    # Maximum message size in bytes (default 64MB)
    max_message_size: int = int(os.getenv("FLIGHT_MAX_MESSAGE_SIZE", str(64 * 1024 * 1024)))

    # Whether to require authentication (follows auth_enabled flag if not set)
    require_auth: bool = os.getenv("FLIGHT_REQUIRE_AUTH", "true").lower() == "true"


@dataclass
class RustFlightConfig:
    """Rust Arrow Flight server configuration.

    The Rust Flight server provides a high-performance data plane using
    DataFusion for query execution. It connects to the Python API via
    the Iceberg REST Catalog protocol.
    """

    # Whether Rust Flight server is enabled (runs as separate container)
    enabled: bool = os.getenv("RUST_FLIGHT_ENABLED", "true").lower() == "true"

    # gRPC port for Rust Flight server
    port: int = int(os.getenv("FLIGHT_RUST_PORT", "8816"))

    # Host where Rust Flight server runs (for client routing)
    host: str = os.getenv("FLIGHT_RUST_HOST", "localhost")

    # Iceberg REST Catalog URI (Python API endpoint)
    rest_catalog_uri: str = os.getenv(
        "ICEBERG_REST_URI",
        f"http://{os.getenv('PLATFORM_URL', '192.168.1.18')}:8000/v1/catalyst"
    )

    # Whether to require authentication
    require_auth: bool = os.getenv("FLIGHT_REQUIRE_AUTH", "true").lower() == "true"

    @property
    def flight_url(self) -> str:
        """Get the full Rust Flight server URL."""
        return f"grpc://{self.host}:{self.port}"


@dataclass
class FusionConfig:
    """Fusion Tables configuration."""

    hot_tier_base_path: str = os.getenv("FUSION_HOT_TIER_PATH", "data/fusion")
    default_row_threshold: int = int(os.getenv("FUSION_ROW_THRESHOLD", "50000"))
    default_time_threshold_hours: int = int(os.getenv("FUSION_TIME_THRESHOLD_HOURS", "6"))
    default_target_file_size_mb: int = int(os.getenv("FUSION_TARGET_FILE_SIZE_MB", "128"))


def _ingestion_allowed_paths() -> list[str]:
    """INGESTION_ALLOWED_PATHS, falling back to the legacy CATALYST_* var."""
    raw = os.getenv("INGESTION_ALLOWED_PATHS") or os.getenv(
        "CATALYST_ALLOWED_INGESTION_PATHS", "/data,/var/catalyst/data"
    )
    return [p.strip() for p in raw.split(",") if p.strip()]


@dataclass
class IngestionConfig:
    """Ingestion subsystem configuration (spec: Data Ingestion plan §0.4).

    default_factory (not import-time getenv) so instances pick up the
    current environment — required for tests and config reloads.
    """

    # Per-file upload cap (D5); enforced from Phase 2.1
    max_upload_mb: int = field(
        default_factory=lambda: int(os.getenv("INGESTION_MAX_UPLOAD_MB", "512"))
    )
    # Aggregate cap for /ingest/bulk* (D5)
    max_request_mb: int = field(
        default_factory=lambda: int(os.getenv("INGESTION_MAX_REQUEST_MB", "2048"))
    )
    # Batched-read size for streaming decodes
    batch_rows: int = field(
        default_factory=lambda: int(os.getenv("INGESTION_BATCH_ROWS", "100000"))
    )
    # Allowed base dirs for server-side file/directory ingestion
    # (migrated from CATALYST_ALLOWED_INGESTION_PATHS, which still works)
    allowed_paths: list[str] = field(default_factory=_ingestion_allowed_paths)
    # Dead-letter capture (Phase 2.3)
    rejects_enabled: bool = field(
        default_factory=lambda: os.getenv("INGESTION_REJECTS_ENABLED", "true").lower()
        in ("true", "1", "yes")
    )
    rejects_max_rows: int = field(
        default_factory=lambda: int(os.getenv("INGESTION_REJECTS_MAX_ROWS", "10000"))
    )
    # S3 drop-zone (Phase 5, D12)
    dropzone_bucket: str = field(
        default_factory=lambda: os.getenv(
            "INGESTION_DROPZONE_BUCKET", "catalyst-landing"
        )
    )
    dropzone_secret: str = field(
        default_factory=lambda: os.getenv("INGESTION_DROPZONE_SECRET", "")
    )


# Streams that must never reach the durable Iceberg event log, whatever the
# configuration says. Identity events stay out of the lake by owner decision
# (CAT-208): the lake has no per-table ACL, so anything in
# catalyst.system.events is visible to every query-module user. They live
# only in the hot tier, behind user_management GBAC.
#
# The Foundry streams stay out for the same reason (CAT-396): each of their
# events belongs to one Workspace, and a table every query user can read
# cannot keep one Workspace's events from another's members.
NEVER_PERSISTED_STREAMS: tuple[str, ...] = ("events:auth", "events:serving", "events:compute")


def _excluded_event_log_streams() -> tuple[str, ...]:
    """NEVER_PERSISTED_STREAMS plus the extras in EVENT_LOG_EXCLUDED_STREAMS."""
    extras = (s.strip() for s in os.getenv("EVENT_LOG_EXCLUDED_STREAMS", "").split(","))
    return NEVER_PERSISTED_STREAMS + tuple(
        s for s in dict.fromkeys(extras) if s and s not in NEVER_PERSISTED_STREAMS
    )


@dataclass
class EventLogConfig:
    """Durable Iceberg event log (drained from the events:all firehose)."""

    # Target table: <namespace>.<table_name>. The namespace is two-level so
    # the query engine's 3-part resolution works; the first segment must
    # NOT be "system" (DuckDB reserves it as a built-in catalog name).
    namespace: str = os.getenv("EVENT_LOG_NAMESPACE", "catalyst.system")
    table_name: str = os.getenv("EVENT_LOG_TABLE", "events")

    # Storage tier for bucket routing (append-only raw facts = bronze)
    tier: str = os.getenv("EVENT_LOG_TIER", "bronze")

    # Flush policy: whichever comes first; never flush empty
    flush_interval_seconds: int = int(os.getenv("EVENT_LOG_FLUSH_INTERVAL_SECONDS", "60"))
    flush_batch_size: int = int(os.getenv("EVENT_LOG_FLUSH_BATCH_SIZE", "1000"))

    # Entries per XREADGROUP call
    read_count: int = int(os.getenv("EVENT_LOG_READ_COUNT", "500"))

    # Streams never persisted to the lake: NEVER_PERSISTED_STREAMS plus any
    # extras an operator lists in EVENT_LOG_EXCLUDED_STREAMS. The env var
    # can add streams but cannot remove the mandatory ones.
    excluded_streams: tuple[str, ...] = field(default_factory=_excluded_event_log_streams)

    # Consumer group on events:all (multi-replica safe)
    consumer_group: str = os.getenv("EVENT_LOG_CONSUMER_GROUP", "event-log-drain")

    @property
    def table_identifier(self) -> str:
        return f"{self.namespace}.{self.table_name}"


@dataclass
class Settings:
    """Main settings container."""

    platform: PlatformConfig = field(default_factory=PlatformConfig)
    s3: S3Config = field(default_factory=S3Config)
    catalog: CatalogConfig = field(default_factory=CatalogConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    cors: CorsConfig = field(default_factory=CorsConfig)
    app_db: AppDbConfig = field(default_factory=AppDbConfig)
    duckdb: DuckDBConfig = field(default_factory=DuckDBConfig)
    worker: WorkerConfig = field(default_factory=WorkerConfig)
    valkey: ValkeyConfig = field(default_factory=ValkeyConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    flight: FlightConfig = field(default_factory=FlightConfig)
    rust_flight: RustFlightConfig = field(default_factory=RustFlightConfig)
    fusion: FusionConfig = field(default_factory=FusionConfig)
    event_log: EventLogConfig = field(default_factory=EventLogConfig)
    ingestion: IngestionConfig = field(default_factory=IngestionConfig)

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
            pg_host=os.getenv("CATALOG_PG_HOST", CatalogConfig.pg_host),
            pg_port=int(os.getenv("CATALOG_PG_PORT", str(CatalogConfig.pg_port))),
            pg_database=os.getenv("CATALOG_PG_DATABASE", CatalogConfig.pg_database),
            pg_user=os.getenv("CATALOG_PG_USER", CatalogConfig.pg_user),
            pg_password=os.getenv("CATALOG_PG_PASSWORD", CatalogConfig.pg_password),
        )
        auth = AuthConfig(
            supabase_url=os.getenv("SUPABASE_URL", AuthConfig.supabase_url),
            supabase_anon_key=os.getenv("SUPABASE_ANON_KEY", AuthConfig.supabase_anon_key),
            supabase_service_key=os.getenv("SUPABASE_SERVICE_KEY", AuthConfig.supabase_service_key),
            supabase_jwt_secret=os.getenv("SUPABASE_JWT_SECRET", ""),
            identity_provider=os.getenv("IDENTITY_PROVIDER", "supabase"),
            session_lifetime_seconds=int(os.getenv("AUTH_SESSION_LIFETIME", "3600")),
            refresh_token_lifetime_seconds=int(os.getenv("AUTH_REFRESH_LIFETIME", "604800")),
            api_key_prefix=os.getenv("AUTH_API_KEY_PREFIX", "sk_live_"),
            webhook_secret=os.getenv("AUTH_WEBHOOK_SECRET", ""),
        )
        app_db = AppDbConfig(
            pg_host=os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost")),
            pg_port=int(os.getenv("APP_DB_PORT", os.getenv("SUPABASE_DB_PORT", "5433"))),
            pg_database=os.getenv("APP_DB_DATABASE", "supabase"),
            pg_user=os.getenv("APP_DB_USER", "supabase"),
            pg_password=os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", "")),
        )
        return cls(s3=s3, catalog=catalog, auth=auth, app_db=app_db)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings.from_env()


# ============================================================================
# Hybrid Configuration Loader
# ============================================================================

# Mapping of database config keys to environment variables
CONFIG_KEY_MAPPING = {
    "s3.endpoint": "S3_ENDPOINT",
    "s3.access_key": "S3_ACCESS_KEY",
    "s3.secret_key": "S3_SECRET_KEY",
    "s3.bucket": "S3_BUCKET",
    "s3.region": "S3_REGION",
    "catalog.name": "CATALOG_NAME",
    "catalog.pg_host": "CATALOG_PG_HOST",
    "catalog.pg_port": "CATALOG_PG_PORT",
    "catalog.pg_database": "CATALOG_PG_DATABASE",
    "catalog.pg_user": "CATALOG_PG_USER",
    "catalog.pg_password": "CATALOG_PG_PASSWORD",
}


class HybridConfigLoader:
    """
    Configuration loader that supports database-first loading with .env fallback.

    Resolution order:
    1. Database (if available)
    2. Environment variables
    3. Default values
    """

    def __init__(
        self,
        db_connection: Optional[str] = None,
        cache_ttl: int = 300,
        environment: str = "production",
    ):
        self._cache: dict[str, tuple[Any, float]] = {}
        self._cache_ttl = cache_ttl
        self._environment = environment
        self._db_available = False
        self._repository = None

        if db_connection:
            self._init_db(db_connection)

    def _init_db(self, connection_string: str) -> None:
        """Initialize database connection."""
        try:
            from core.config_repository import ConfigRepository

            self._repository = ConfigRepository(connection_string)
            self._db_available = self._repository.health_check()
            if self._db_available:
                logger.info("Hybrid config loader connected to database")
            else:
                logger.warning("Database health check failed, using env-only mode")
        except Exception as e:
            logger.warning(f"Failed to initialize database config: {e}")
            self._db_available = False

    def _get_from_db(self, key: str) -> Optional[Any]:
        """Get configuration value from database."""
        if not self._db_available or not self._repository:
            return None

        try:
            config = self._repository.get(key, self._environment)
            if config:
                return config.config_value
            return None
        except Exception as e:
            logger.warning(f"Database config fetch failed for {key}: {e}")
            return None

    def _get_from_env(self, key: str, default: Any = None) -> Any:
        """Get configuration value from environment variables."""
        env_key = CONFIG_KEY_MAPPING.get(key)
        if env_key:
            return os.getenv(env_key, default)
        # Fallback: convert dot notation to env var format
        env_key = key.upper().replace(".", "_")
        return os.getenv(env_key, default)

    def get(self, key: str, default: Any = None, bypass_cache: bool = False) -> Any:
        """
        Get configuration value with hybrid resolution.

        Args:
            key: Configuration key in dot notation (e.g., 's3.endpoint')
            default: Default value if not found
            bypass_cache: Skip cache and fetch fresh value

        Returns:
            Configuration value or default
        """
        cache_key = f"{key}:{self._environment}"

        # Check cache
        if not bypass_cache and cache_key in self._cache:
            value, timestamp = self._cache[cache_key]
            if time.time() - timestamp < self._cache_ttl:
                return value

        # Try database first
        value = self._get_from_db(key)
        if value is not None:
            logger.debug(f"Config '{key}' loaded from database")
            self._cache[cache_key] = (value, time.time())
            return value

        # Fallback to environment
        value = self._get_from_env(key, default)
        if value is not None:
            logger.warning(
                f"Config '{key}' not found in database, using environment variable fallback"
            )
            self._cache[cache_key] = (value, time.time())
        else:
            logger.warning(
                f"Config '{key}' not found in database or environment, using default: {default}"
            )
        return value

    def get_with_source(self, key: str, default: Any = None) -> ConfigValue:
        """
        Get configuration value with source information.

        Args:
            key: Configuration key in dot notation (e.g., 's3.endpoint')
            default: Default value if not found

        Returns:
            ConfigValue with value and source information
        """
        cache_key = f"{key}:{self._environment}"

        # Check cache first
        if cache_key in self._cache:
            value, timestamp = self._cache[cache_key]
            if time.time() - timestamp < self._cache_ttl:
                # Note: We don't know original source from cache, mark as cached
                return ConfigValue(
                    value=value,
                    source=ConfigSource.CACHE,
                    key=key,
                    cached_at=timestamp,
                )

        # Try database first
        db_value = self._get_from_db(key)
        if db_value is not None:
            self._cache[cache_key] = (db_value, time.time())
            return ConfigValue(
                value=db_value,
                source=ConfigSource.DATABASE,
                key=key,
            )

        # Try environment variable
        env_key = CONFIG_KEY_MAPPING.get(key, key.upper().replace(".", "_"))
        env_value = os.getenv(env_key)
        if env_value is not None:
            self._cache[cache_key] = (env_value, time.time())
            return ConfigValue(
                value=env_value,
                source=ConfigSource.ENVIRONMENT,
                key=key,
                env_var=env_key,
            )

        # Return default
        return ConfigValue(
            value=default,
            source=ConfigSource.DEFAULT,
            key=key,
        )

    def get_all_sources(self) -> dict[str, ConfigValue]:
        """
        Get all known configuration keys with their sources.

        Returns:
            Dictionary mapping config keys to ConfigValue objects
        """
        sources = {}
        for key in CONFIG_KEY_MAPPING.keys():
            sources[key] = self.get_with_source(key)
        return sources

    def invalidate_cache(self, key: Optional[str] = None) -> list[str]:
        """
        Invalidate cache entries.

        Args:
            key: Specific key to invalidate, or None to clear all

        Returns:
            List of invalidated cache keys
        """
        if key:
            invalidated = [k for k in self._cache.keys() if k.startswith(f"{key}:")]
            for k in invalidated:
                self._cache.pop(k, None)
            return invalidated
        else:
            invalidated = list(self._cache.keys())
            self._cache.clear()
            return invalidated

    def is_db_available(self) -> bool:
        """Check if database is available for configuration."""
        return self._db_available

    @property
    def cache_entries(self) -> int:
        """Get number of cached entries."""
        return len(self._cache)

    @property
    def cache_ttl(self) -> int:
        """Get cache TTL in seconds."""
        return self._cache_ttl

    def load_settings(self) -> Settings:
        """Load complete Settings object using hybrid resolution."""
        # S3 config is fallback - primary config is in storage_buckets table
        s3 = S3Config(
            endpoint=self.get("s3.endpoint", "http://localhost:9000"),
            access_key=self.get("s3.access_key", "minioadmin"),
            secret_key=self.get("s3.secret_key", "minioadmin"),
            bucket=self.get("s3.bucket", "data"),
            region=self.get("s3.region", "us-east-1"),
        )

        catalog = CatalogConfig(
            name=self.get("catalog.name", "catalyst"),
            pg_host=self.get("catalog.pg_host", "localhost"),
            pg_port=int(self.get("catalog.pg_port", 5432)),
            pg_database=self.get("catalog.pg_database", "iceberg_catalog"),
            pg_user=self.get("catalog.pg_user", "catalyst"),
            pg_password=self.get("catalog.pg_password", ""),
        )

        return Settings(s3=s3, catalog=catalog)


# Global hybrid loader instance
_hybrid_loader: Optional[HybridConfigLoader] = None


def _build_config_db_uri() -> Optional[str]:
    """Build database URI for config repository (App Database / Supabase)."""
    host = os.getenv("APP_DB_HOST", os.getenv("SUPABASE_DB_HOST", "localhost"))
    port = os.getenv("APP_DB_PORT", os.getenv("SUPABASE_DB_PORT", "5433"))
    database = os.getenv("APP_DB_DATABASE", "supabase")
    user = os.getenv("APP_DB_USER", "supabase")
    password = os.getenv("APP_DB_PASSWORD", os.getenv("SUPABASE_DB_PASSWORD", ""))

    if not password:
        return None

    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def get_app_db_uri() -> Optional[str]:
    """Get the application database URI (Supabase PostgreSQL)."""
    return _build_config_db_uri()


def get_catalog_db_uri() -> Optional[str]:
    """Get the catalog database URI (Iceberg PostgreSQL).

    This is the database that stores Iceberg catalog metadata and
    views-related tables. Separate from the Supabase App DB.
    """
    settings = get_settings()
    catalog = settings.catalog

    if not catalog.pg_password:
        return None

    return (
        f"postgresql://{catalog.pg_user}:{catalog.pg_password}"
        f"@{catalog.pg_host}:{catalog.pg_port}/{catalog.pg_database}"
    )


def get_hybrid_loader() -> HybridConfigLoader:
    """Get or create the hybrid configuration loader."""
    global _hybrid_loader

    if _hybrid_loader is None:
        db_uri = _build_config_db_uri()
        environment = os.getenv("ENVIRONMENT", "production")
        _hybrid_loader = HybridConfigLoader(
            db_connection=db_uri,
            cache_ttl=300,
            environment=environment,
        )

    return _hybrid_loader


def get_hybrid_settings() -> Settings:
    """Get settings using hybrid loader (DB first, env fallback)."""
    loader = get_hybrid_loader()
    return loader.load_settings()


def invalidate_settings_cache() -> list[str]:
    """Invalidate all settings cache."""
    get_settings.cache_clear()

    if _hybrid_loader:
        return _hybrid_loader.invalidate_cache()
    return []


def is_feature_enabled(flag_key: str, strict: bool = False) -> bool:
    """
    Check if a feature flag is enabled.

    Args:
        flag_key: Feature flag key
        strict: If True, raise error instead of falling back to environment.
                Use for security-critical flags where env fallback could be dangerous.

    Returns:
        True if enabled, False otherwise

    Raises:
        RuntimeError: If strict=True and database is unavailable or flag not found
    """
    # Legacy alias: the boolean `infrastructure_enabled` flag was replaced by
    # the tri-state `infrastructure_mode` config (disabled | docker | k8s).
    # Treat any non-'disabled' mode as enabled so existing callers keep working.
    if flag_key == "infrastructure_enabled":
        return get_infrastructure_mode(strict=strict) != "disabled"

    loader = get_hybrid_loader()

    if loader.is_db_available() and loader._repository:
        try:
            return loader._repository.is_flag_enabled(flag_key)
        except Exception as e:
            if strict:
                raise RuntimeError(
                    f"Cannot load feature flag '{flag_key}' from database: {e}. "
                    "Strict mode is enabled - environment fallback is not allowed."
                )
            logger.warning(
                f"Database error checking feature flag '{flag_key}': {e}, "
                "falling back to environment variable"
            )

    # Database unavailable
    if strict:
        raise RuntimeError(
            f"Feature flag '{flag_key}' cannot be loaded - database is unavailable. "
            "Strict mode is enabled - environment fallback is not allowed. "
            "Ensure the database is accessible or disable strict mode."
        )

    # Fallback to environment variable
    env_key = f"FEATURE_{flag_key.upper()}"
    env_value = os.getenv(env_key, "false").lower() == "true"

    if not loader.is_db_available():
        logger.warning(
            f"Feature flag '{flag_key}' loaded from environment ({env_key}={env_value}) "
            "because database is unavailable"
        )

    return env_value


def is_feature_enabled_strict(flag_key: str) -> bool:
    """
    Check if a feature flag is enabled (strict mode).

    Use this for security-critical flags where falling back to environment
    variables could be dangerous (e.g., auth_enabled in high-security environments).

    Args:
        flag_key: Feature flag key

    Returns:
        True if enabled, False otherwise

    Raises:
        RuntimeError: If database is unavailable or flag cannot be loaded
    """
    return is_feature_enabled(flag_key, strict=True)


INFRASTRUCTURE_MODES = ("disabled", "docker", "k8s")


def get_infrastructure_mode(strict: bool = False) -> str:
    """
    Return the infrastructure module backend mode.

    Reads the `infrastructure_mode` row from `app_config`. Falls back to the
    `INFRASTRUCTURE_MODE` environment variable when the database is unavailable,
    defaulting to 'disabled'. Unknown values are coerced to 'disabled'.

    Args:
        strict: If True, raise RuntimeError instead of falling back to env.

    Returns:
        'disabled', 'docker', or 'k8s'.

    Raises:
        RuntimeError: If strict=True and the value cannot be resolved from DB.
    """
    loader = get_hybrid_loader()

    if loader.is_db_available() and loader._repository:
        try:
            item = loader._repository.get("infrastructure_mode")
            if item is not None:
                value = item.config_value
                if isinstance(value, str) and value in INFRASTRUCTURE_MODES:
                    return value
                logger.warning(
                    f"Unexpected infrastructure_mode value in DB: {value!r}; coercing to 'disabled'"
                )
                return "disabled"
        except Exception as e:
            if strict:
                raise RuntimeError(
                    f"Cannot load infrastructure_mode from database: {e}. "
                    "Strict mode is enabled - environment fallback is not allowed."
                )
            logger.warning(
                f"Database error reading infrastructure_mode: {e}; falling back to env"
            )

    if strict:
        raise RuntimeError(
            "infrastructure_mode cannot be loaded - database is unavailable. "
            "Strict mode is enabled - environment fallback is not allowed."
        )

    env_value = os.getenv("INFRASTRUCTURE_MODE", "disabled").lower()
    if env_value in INFRASTRUCTURE_MODES:
        return env_value
    return "disabled"


def is_shield_fail_open() -> bool:
    """Whether the query path should FAIL OPEN when the Shield policy engine is
    unavailable (CAT-118).

    Default is False = **fail closed**: if Shield errors/times out/is unreachable
    while ``data_policies`` is enabled, the query is BLOCKED rather than returned
    with masking and row filters silently dropped (a data leak). An operator who
    explicitly prefers availability over masking guarantees can opt back into the
    legacy fail-open behavior by setting ``SHIELD_FAIL_OPEN=true`` — an explicit,
    logged, auditable escape hatch, never a silent default.
    """
    return os.getenv("SHIELD_FAIL_OPEN", "false").strip().lower() in ("1", "true", "yes")


def is_auth_enabled() -> bool:
    """
    Check if authentication is enabled (fail-closed).

    When the database is available, queries the auth_enabled feature flag.
    When the database is unavailable:
    - If FEATURE_AUTH_ENABLED env var is explicitly set, honor it
    - Otherwise, default to True (auth enabled) for security

    Returns:
        True if auth should be enabled, False only if explicitly disabled
    """
    loader = get_hybrid_loader()

    if loader.is_db_available() and loader._repository:
        try:
            return loader._repository.is_flag_enabled("auth_enabled")
        except Exception as e:
            logger.warning(
                f"Database error checking auth_enabled flag: {e}. "
                "Failing closed (auth enabled)."
            )
            return True  # fail-closed

    # Database unavailable - check for explicit env var override
    env_key = "FEATURE_AUTH_ENABLED"
    env_value = os.getenv(env_key)

    if env_value is not None:
        # Operator explicitly set the env var - honor their choice
        result = env_value.lower() == "true"
        logger.warning(
            f"Auth flag loaded from environment ({env_key}={env_value}) "
            "because database is unavailable"
        )
        return result

    # No DB, no env var - fail-closed (auth enabled)
    logger.warning(
        "Database unavailable and FEATURE_AUTH_ENABLED not set. "
        "Defaulting to auth ENABLED (fail-closed)."
    )
    return True


def is_dev_super_admin_bypass() -> bool:
    """
    Check if dev super admin bypass is enabled (strict mode, fail-closed).

    When enabled AND auth is enabled:
    - Login flow still works (UI can authenticate)
    - API endpoints skip token validation
    - All requests treated as super admin

    This is for DEVELOPMENT ONLY. Never enable in production.

    Returns:
        True if dev_super_admin_bypass flag is enabled, False if DB unavailable
    """
    try:
        return is_feature_enabled_strict("dev_super_admin_bypass")
    except RuntimeError:
        return False  # fail-closed: bypass disabled when DB unavailable


def get_auth_config() -> AuthConfig:
    """
    Get the authentication configuration.

    Returns:
        AuthConfig instance with current settings
    """
    settings = get_settings()
    return settings.auth


def get_scheduler_config() -> SchedulerConfig:
    """
    Get the scheduler configuration.

    Returns:
        SchedulerConfig instance with current settings
    """
    settings = get_settings()
    return settings.scheduler


def is_scheduler_enabled() -> bool:
    """
    Check if scheduler background execution is enabled.

    Returns:
        True if SCHEDULER_ENABLED is true, False otherwise
    """
    return get_scheduler_config().enabled


def get_duckdb_config() -> DuckDBConfig:
    """
    Get the DuckDB configuration.

    Returns:
        DuckDBConfig instance with current settings
    """
    settings = get_settings()
    return settings.duckdb


def get_worker_config() -> WorkerConfig:
    """
    Get the worker configuration.

    Returns:
        WorkerConfig instance with current settings
    """
    settings = get_settings()
    return settings.worker


def get_platform_config() -> PlatformConfig:
    """
    Get the platform configuration.

    Returns:
        PlatformConfig instance with current settings
    """
    settings = get_settings()
    return settings.platform


def get_platform_url() -> str:
    """
    Get the platform base URL/IP.

    Returns:
        Platform URL (e.g., "192.168.1.18")
    """
    return get_platform_config().platform_url


def get_valkey_config() -> ValkeyConfig:
    """
    Get the Valkey configuration.

    Returns:
        ValkeyConfig instance with current settings
    """
    settings = get_settings()
    return settings.valkey


def is_valkey_enabled() -> bool:
    """
    Check if Valkey is enabled.

    Returns:
        True if VALKEY_ENABLED is true, False otherwise
    """
    return get_valkey_config().enabled


def get_rust_flight_config() -> RustFlightConfig:
    """
    Get the Rust Flight server configuration.

    Returns:
        RustFlightConfig instance with current settings
    """
    settings = get_settings()
    return settings.rust_flight


def is_rust_flight_enabled() -> bool:
    """
    Check if Rust Flight server is enabled.

    Returns:
        True if RUST_FLIGHT_ENABLED is true, False otherwise
    """
    return get_rust_flight_config().enabled


def get_fusion_config() -> FusionConfig:
    """
    Get the Fusion Tables configuration.

    Returns:
        FusionConfig instance with current settings
    """
    settings = get_settings()
    return settings.fusion


def get_ingestion_config() -> IngestionConfig:
    """
    Get the ingestion subsystem configuration.

    Returns:
        IngestionConfig instance with current settings
    """
    settings = get_settings()
    return settings.ingestion
