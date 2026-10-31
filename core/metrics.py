"""Application metrics for Prometheus."""

from prometheus_client import Counter, Histogram, Gauge

# Application info. A Gauge (not Info): Info values are held in-memory only and
# are dropped by MultiProcessCollector, so under --workers 2 the metric would
# vanish. Exposition is identical: catalyst_app_info{version=..} 1.0
APP_INFO = Gauge(
    'catalyst_app_info',
    'Catalyst AI Datalake information',
    ['version', 'catalog_type'],
    multiprocess_mode="mostrecent",
)

# HTTP request metrics
HTTP_REQUEST_TOTAL = Counter(
    'catalyst_http_requests_total',
    'Total HTTP requests',
    ['method', 'endpoint', 'status']
)

HTTP_REQUEST_DURATION = Histogram(
    'catalyst_http_request_duration_seconds',
    'HTTP request duration in seconds',
    ['method', 'endpoint'],
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0]
)

# Auth metrics
AUTH_AUDIT_WRITE_FAILURES = Counter(
    'catalyst_auth_audit_write_failures_total',
    'Auth audit log writes that failed and were dropped',
    ['event_type']
)

AUTH_EVENTS_PUBLISH_FAILURES = Counter(
    'catalyst_auth_events_publish_failures_total',
    'Identity events that failed to publish to the Event Hub and were dropped (CAT-198)',
    ['event_type']
)

# Catalog metrics
CATALOG_TABLES_TOTAL = Gauge(
    'catalyst_catalog_tables_total',
    'Total number of tables in the catalog',
    multiprocess_mode="mostrecent",
)

CATALOG_NAMESPACES_TOTAL = Gauge(
    'catalyst_catalog_namespaces_total',
    'Total number of namespaces in the catalog',
    multiprocess_mode="mostrecent",
)

# Query metrics
QUERY_EXECUTION_TOTAL = Counter(
    'catalyst_query_executions_total',
    'Total SQL query executions',
    ['status']
)

QUERY_EXECUTION_DURATION = Histogram(
    'catalyst_query_duration_seconds',
    'Query execution duration in seconds',
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0]
)

# Ingestion metrics
INGESTION_TOTAL = Counter(
    'catalyst_ingestions_total',
    'Total data ingestion operations',
    ['source_type', 'status']
)

INGESTION_ROWS = Counter(
    'catalyst_ingestion_rows_total',
    'Total rows ingested',
    ['namespace', 'table']
)


# Event Hub metrics
EVENTS_PUBLISHED_TOTAL = Counter(
    'catalyst_events_published_total',
    'Total events published to the Event Hub',
    ['stream', 'event_type']
)

EVENTS_PUBLISH_ERRORS_TOTAL = Counter(
    'catalyst_events_publish_errors_total',
    'Total Event Hub publish errors',
    ['stream']
)

EVENTS_STREAM_LENGTH = Gauge(
    'catalyst_events_stream_length',
    'Current length of each Event Hub stream',
    ['stream'],
    multiprocess_mode="mostrecent",
)

WEBHOOK_DELIVERIES_TOTAL = Counter(
    'catalyst_webhook_deliveries_total',
    'Total webhook delivery attempts',
    ['status']
)

SSE_CONNECTIONS_ACTIVE = Gauge(
    'catalyst_sse_connections_active',
    'Number of active SSE connections',
    multiprocess_mode="livesum",
)

EVENTS_CONSUMED_TOTAL = Counter(
    'catalyst_events_consumed_total',
    'Total events consumed via consumer groups',
    ['stream', 'consumer_group']
)


def init_app_info(version: str = "0.1.0", catalog_type: str = "sqlite"):
    """Initialize application info metric."""
    APP_INFO.labels(version=version, catalog_type=catalog_type).set(1)
