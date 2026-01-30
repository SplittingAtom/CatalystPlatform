# Catalyst SQL Catalog: Strategic Enhancement Roadmap

**Document Version**: 1.0
**Last Updated**: 2026-01-22
**Status**: Planning

## Executive Summary

This document outlines a strategic roadmap to transform Catalyst's SQL Catalog from a basic Iceberg catalog implementation into an **enterprise-grade intelligent data catalog platform**. The enhancements will create a competitive moat against AWS Glue, Nessie, and traditional Hive Metastore while maintaining our self-hosted, vendor-neutral positioning.

**Investment**: ~137 engineering days (~7 months with 1 engineer, or ~2 months with 3 engineers)
**Expected ROI**: $500K-$2M annually for mid-size organizations
**Timeline**: 6-month phased rollout

---

## Current State Assessment

### Strengths
- ✅ Clean SQL Catalog implementation (PostgreSQL backend)
- ✅ Unique multi-bucket routing capability
- ✅ Separation of catalog DB (5432) and app DB (5433)
- ✅ S3-compatible storage support (vendor-neutral)
- ✅ Integration with DuckDB, Polars, PyArrow

### Gaps
- ❌ No observability (metrics, profiling, health checks)
- ❌ No audit trail for compliance
- ❌ No catalog-level access control (RBAC)
- ❌ No versioning or rollback capabilities
- ❌ Limited performance optimization
- ❌ No AI-powered insights or recommendations
- ❌ No developer tooling (CLI, SDK)
- ❌ No migration tools for Hive/Glue adoption

### Competitive Positioning

> **See Also**: [Comprehensive Competitive Positioning](competitive-positioning.md) for detailed comparison against Dremio, Starburst, Cloudera, and other on-premises lakehouse platforms.

#### Catalog-Level Comparison

| Feature | Catalyst (Current) | AWS Glue | Nessie | Hive Metastore |
|---------|-------------------|----------|--------|----------------|
| Multi-bucket routing | ✅ | ❌ | ❌ | ❌ |
| Catalog versioning | ❌ | ❌ | ✅ | ❌ |
| Fine-grained RBAC | ❌ | ✅ | ✅ | ❌ |
| Audit trail | ❌ | ✅ | ✅ | ❌ |
| Observability | ❌ | ✅ | ❌ | ❌ |
| Self-hosted | ✅ | ❌ | ✅ | ✅ |
| Cost model | Fixed | Variable | Fixed | Fixed |

#### Platform-Level Comparison (vs On-Prem Lakehouse Tools)

| Feature | **Catalyst** | **Dremio** | **Starburst** | **Cloudera** |
|---------|-------------|-----------|--------------|-------------|
| **Self-Hosted** | ✅ Native | ⚠️ Hybrid only | ✅ Enterprise | ✅ Private Cloud |
| **Open Source** | ✅ | ❌ | ❌ | ❌ |
| **Multi-Bucket Routing** | ✅ Unique | ❌ | ❌ | ❌ |
| **Schema Evolution** | ✅ | ✅ | ✅ | ✅ |
| **Time Travel** | ✅ | ✅ | ✅ | ✅ |
| **Data Wrangling** | ✅ 50+ ops | ✅ | ❌ | ✅ |
| **BI Dashboards** | ✅ | ✅ | ❌ | ✅ |
| **Federation** | ❌ | ⚠️ | ✅ 50+ connectors | ✅ |
| **Multi-Format** | ❌ Iceberg only | ❌ | ✅ All three | ✅ |
| **Setup Time** | ~30 min | Hours-Days | Hours-Days | Days-Weeks |
| **Min Resources** | 4GB RAM | 16GB+ RAM | 32GB+ RAM | 100GB+ RAM |

#### Strategic Position

**Target Market**: Mid-size organizations (100-1000 employees) wanting on-premises lakehouse without vendor lock-in.

**Key Differentiators**:
1. **Lowest barrier to entry** - Docker Compose vs Kubernetes clusters
2. **True open source** - No license costs ($0 vs $100K+/year)
3. **Unique multi-bucket routing** - Data tiering not available elsewhere
4. **Modern UX** - Next.js 15 / React 19 vs older enterprise UIs

**Goal**: Fill catalog gaps while maintaining platform-level advantages.

---

## Phase 1: Operational Foundation (Month 1)

**Goal**: Production-ready, debuggable catalog with operational excellence.
**Duration**: ~18 days
**Dependencies**: None

### 1.1 Catalog Observability & Metrics

**Problem**: No visibility into catalog health, performance, or usage patterns.

**Solution**: Comprehensive Prometheus metrics integration.

**Implementation**:

```python
# core/catalog_metrics.py
"""Prometheus metrics for catalog operations."""

from prometheus_client import Counter, Histogram, Gauge, Summary
import time
from functools import wraps
from typing import Callable, Any
import logging

logger = logging.getLogger(__name__)

# Operation counters
catalog_operations_total = Counter(
    'catalyst_catalog_operations_total',
    'Total catalog operations by type',
    ['operation', 'namespace', 'status']
)

# Operation duration
catalog_operation_duration = Histogram(
    'catalyst_catalog_operation_duration_seconds',
    'Catalog operation duration in seconds',
    ['operation'],
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 2.5, 5.0, 10.0]
)

# Resource gauges
catalog_namespaces_total = Gauge(
    'catalyst_catalog_namespaces_total',
    'Total number of namespaces',
    ['domain']
)

catalog_tables_total = Gauge(
    'catalyst_catalog_tables_total',
    'Total number of tables',
    ['domain', 'tier']
)

catalog_storage_bytes = Gauge(
    'catalyst_catalog_storage_bytes',
    'Estimated storage usage by tier',
    ['tier', 'bucket']
)

catalog_snapshots_total = Gauge(
    'catalyst_catalog_snapshots_total',
    'Total number of snapshots across all tables'
)

# Query metrics
catalog_table_queries = Counter(
    'catalyst_catalog_table_queries_total',
    'Number of queries per table',
    ['table_identifier']
)

catalog_cache_hits = Counter(
    'catalyst_catalog_cache_hits_total',
    'Cache hit counter',
    ['cache_type']
)

catalog_cache_misses = Counter(
    'catalyst_catalog_cache_misses_total',
    'Cache miss counter',
    ['cache_type']
)

# Error tracking
catalog_errors = Counter(
    'catalyst_catalog_errors_total',
    'Total catalog errors',
    ['operation', 'error_type']
)

# Database connection pool
catalog_db_connections = Gauge(
    'catalyst_catalog_db_connections',
    'Active database connections',
    ['state']  # active, idle
)


def track_operation(operation_name: str):
    """Decorator to track catalog operation metrics."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            start_time = time.time()
            status = 'success'
            namespace = kwargs.get('namespace', 'unknown')

            try:
                result = func(*args, **kwargs)
                return result
            except Exception as e:
                status = 'error'
                error_type = type(e).__name__
                catalog_errors.labels(
                    operation=operation_name,
                    error_type=error_type
                ).inc()
                raise
            finally:
                duration = time.time() - start_time
                catalog_operation_duration.labels(
                    operation=operation_name
                ).observe(duration)
                catalog_operations_total.labels(
                    operation=operation_name,
                    namespace=namespace,
                    status=status
                ).inc()

                if duration > 5.0:
                    logger.warning(
                        f"Slow catalog operation: {operation_name} "
                        f"took {duration:.2f}s"
                    )

        return wrapper
    return decorator


class CatalogMetricsCollector:
    """Periodically collect catalog statistics."""

    def __init__(self, catalog):
        self.catalog = catalog

    def collect_metrics(self):
        """Update all gauge metrics."""
        try:
            self._collect_namespace_metrics()
            self._collect_table_metrics()
            self._collect_storage_metrics()
            self._collect_snapshot_metrics()
        except Exception as e:
            logger.error(f"Failed to collect catalog metrics: {e}")

    def _collect_namespace_metrics(self):
        """Count namespaces by domain."""
        namespaces = self.catalog.list_namespaces()
        domain_counts = {}

        for ns in namespaces:
            domain = ns.split('.')[0]
            domain_counts[domain] = domain_counts.get(domain, 0) + 1

        for domain, count in domain_counts.items():
            catalog_namespaces_total.labels(domain=domain).set(count)

    def _collect_table_metrics(self):
        """Count tables by domain and tier."""
        tree = self.catalog.get_catalog_tree()

        for domain, domain_data in tree.items():
            for database, db_data in domain_data['databases'].items():
                tier = db_data.get('quality', 'bronze')
                table_count = len(db_data.get('tables', []))

                catalog_tables_total.labels(
                    domain=domain,
                    tier=tier
                ).set(table_count)

    def _collect_storage_metrics(self):
        """Estimate storage usage by tier."""
        # This would integrate with S3 API to get actual bucket sizes
        # For now, set to 0 as placeholder
        for tier in ['bronze', 'silver', 'gold', 'sandbox']:
            catalog_storage_bytes.labels(
                tier=tier,
                bucket='default'
            ).set(0)

    def _collect_snapshot_metrics(self):
        """Count total snapshots."""
        total_snapshots = 0

        try:
            all_tables = self.catalog.list_all_tables()
            for table_id in all_tables:
                try:
                    snapshots = self.catalog.get_table_snapshots(table_id)
                    total_snapshots += len(snapshots)
                except Exception:
                    continue

            catalog_snapshots_total.set(total_snapshots)
        except Exception as e:
            logger.error(f"Failed to collect snapshot metrics: {e}")
```

**Integration with existing Catalog class**:

```python
# core/catalog.py - Add decorator to methods
from core.catalog_metrics import track_operation

class Catalog:
    @track_operation('create_namespace')
    def create_namespace(self, namespace: str, properties: Optional[dict[str, str]] = None) -> str:
        # existing implementation
        pass

    @track_operation('create_table')
    def create_table(self, domain: Domain, database: Database, table: Table) -> str:
        # existing implementation
        pass

    @track_operation('get_table')
    def get_table(self, table_identifier: str):
        # existing implementation
        pass
```

**API endpoint for metrics collection**:

```python
# api/routes/catalog.py - Add background task
from apscheduler.schedulers.background import BackgroundScheduler
from core.catalog_metrics import CatalogMetricsCollector

scheduler = BackgroundScheduler()
metrics_collector = CatalogMetricsCollector(catalog)

# Collect metrics every 60 seconds
scheduler.add_job(
    metrics_collector.collect_metrics,
    'interval',
    seconds=60,
    id='catalog_metrics_collection'
)
scheduler.start()
```

**Grafana Dashboard** (json export):
- Catalog operations/sec by type
- P95 operation latency
- Table count by tier
- Namespace growth over time
- Error rate by operation
- Top 10 slowest operations

**Value Add**:
- Real-time catalog health monitoring
- Performance regression detection
- Capacity planning data
- Usage analytics

**Effort**: 3 days

---

### 1.2 Catalog Change Auditing

**Problem**: No audit trail for compliance (who created/dropped tables, when).

**Solution**: Comprehensive audit log in app database.

**Schema**:

```sql
-- migrations/009_catalog_audit_log.sql
CREATE TABLE catalog_audit_log (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    user_id VARCHAR(255),
    user_email VARCHAR(255),
    operation VARCHAR(50) NOT NULL,
    resource_type VARCHAR(50) NOT NULL,
    resource_identifier TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'success',
    error_message TEXT,
    metadata JSONB,
    ip_address INET,
    user_agent TEXT,
    duration_ms INTEGER
);

CREATE INDEX idx_audit_timestamp ON catalog_audit_log(timestamp DESC);
CREATE INDEX idx_audit_resource ON catalog_audit_log(resource_identifier);
CREATE INDEX idx_audit_user ON catalog_audit_log(user_id);
CREATE INDEX idx_audit_operation ON catalog_audit_log(operation);

-- Partitioning for performance (monthly partitions)
CREATE TABLE catalog_audit_log_2026_01 PARTITION OF catalog_audit_log
    FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
```

**Implementation**:

```python
# core/catalog_auditor.py
"""Catalog audit logging for compliance and security."""

from datetime import datetime
from typing import Optional
from sqlalchemy import create_engine, text
from config.settings import get_app_db_uri
import logging

logger = logging.getLogger(__name__)


class CatalogAuditor:
    """Log and query catalog operations for audit trail."""

    def __init__(self):
        self.engine = create_engine(get_app_db_uri())

    def log_operation(
        self,
        operation: str,
        resource_type: str,
        resource_id: str,
        user_id: Optional[str] = None,
        user_email: Optional[str] = None,
        status: str = 'success',
        error_message: Optional[str] = None,
        metadata: Optional[dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        duration_ms: Optional[int] = None
    ) -> int:
        """
        Log a catalog operation.

        Args:
            operation: Operation type (create_table, drop_table, etc.)
            resource_type: Resource type (namespace, table, domain)
            resource_id: Full resource identifier
            user_id: User ID performing operation
            user_email: User email for human-readable audit
            status: 'success' or 'error'
            error_message: Error details if status='error'
            metadata: Additional operation-specific data
            ip_address: Client IP address
            user_agent: Client user agent
            duration_ms: Operation duration in milliseconds

        Returns:
            Audit log entry ID
        """
        query = text("""
            INSERT INTO catalog_audit_log (
                timestamp,
                user_id,
                user_email,
                operation,
                resource_type,
                resource_identifier,
                status,
                error_message,
                metadata,
                ip_address,
                user_agent,
                duration_ms
            ) VALUES (
                NOW(),
                :user_id,
                :user_email,
                :operation,
                :resource_type,
                :resource_identifier,
                :status,
                :error_message,
                :metadata::jsonb,
                :ip_address::inet,
                :user_agent,
                :duration_ms
            )
            RETURNING id
        """)

        try:
            with self.engine.connect() as conn:
                result = conn.execute(query, {
                    'user_id': user_id,
                    'user_email': user_email,
                    'operation': operation,
                    'resource_type': resource_type,
                    'resource_identifier': resource_id,
                    'status': status,
                    'error_message': error_message,
                    'metadata': metadata,
                    'ip_address': ip_address,
                    'user_agent': user_agent,
                    'duration_ms': duration_ms
                })
                conn.commit()
                return result.fetchone()[0]
        except Exception as e:
            logger.error(f"Failed to log audit entry: {e}")
            # Don't fail the operation if audit logging fails
            return -1

    def get_audit_trail(
        self,
        resource_id: Optional[str] = None,
        user_id: Optional[str] = None,
        operation: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0
    ) -> list[dict]:
        """
        Query audit trail with filters.

        Returns list of audit log entries matching criteria.
        """
        conditions = []
        params = {'limit': limit, 'offset': offset}

        if resource_id:
            conditions.append("resource_identifier = :resource_id")
            params['resource_id'] = resource_id

        if user_id:
            conditions.append("user_id = :user_id")
            params['user_id'] = user_id

        if operation:
            conditions.append("operation = :operation")
            params['operation'] = operation

        if start_time:
            conditions.append("timestamp >= :start_time")
            params['start_time'] = start_time

        if end_time:
            conditions.append("timestamp <= :end_time")
            params['end_time'] = end_time

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        query = text(f"""
            SELECT
                id,
                timestamp,
                user_id,
                user_email,
                operation,
                resource_type,
                resource_identifier,
                status,
                error_message,
                metadata,
                ip_address::text as ip_address,
                user_agent,
                duration_ms
            FROM catalog_audit_log
            WHERE {where_clause}
            ORDER BY timestamp DESC
            LIMIT :limit
            OFFSET :offset
        """)

        with self.engine.connect() as conn:
            result = conn.execute(query, params)
            return [dict(row._mapping) for row in result]

    def get_resource_history(self, resource_id: str, limit: int = 50) -> list[dict]:
        """Get complete history for a specific resource."""
        return self.get_audit_trail(resource_id=resource_id, limit=limit)

    def get_user_activity(self, user_id: str, limit: int = 100) -> list[dict]:
        """Get all operations performed by a user."""
        return self.get_audit_trail(user_id=user_id, limit=limit)

    def get_recent_errors(self, limit: int = 50) -> list[dict]:
        """Get recent failed operations."""
        query = text("""
            SELECT
                id,
                timestamp,
                user_id,
                user_email,
                operation,
                resource_type,
                resource_identifier,
                error_message,
                metadata
            FROM catalog_audit_log
            WHERE status = 'error'
            ORDER BY timestamp DESC
            LIMIT :limit
        """)

        with self.engine.connect() as conn:
            result = conn.execute(query, {'limit': limit})
            return [dict(row._mapping) for row in result]

    def get_statistics(
        self,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None
    ) -> dict:
        """Get audit statistics for a time period."""
        conditions = []
        params = {}

        if start_time:
            conditions.append("timestamp >= :start_time")
            params['start_time'] = start_time

        if end_time:
            conditions.append("timestamp <= :end_time")
            params['end_time'] = end_time

        where_clause = " AND ".join(conditions) if conditions else "TRUE"

        query = text(f"""
            SELECT
                COUNT(*) as total_operations,
                COUNT(DISTINCT user_id) as unique_users,
                COUNT(*) FILTER (WHERE status = 'error') as error_count,
                COUNT(*) FILTER (WHERE status = 'success') as success_count,
                operation,
                COUNT(*) as operation_count
            FROM catalog_audit_log
            WHERE {where_clause}
            GROUP BY operation
            ORDER BY operation_count DESC
        """)

        with self.engine.connect() as conn:
            result = conn.execute(query, params)
            rows = [dict(row._mapping) for row in result]

            if not rows:
                return {
                    'total_operations': 0,
                    'unique_users': 0,
                    'error_count': 0,
                    'success_count': 0,
                    'operations_by_type': []
                }

            return {
                'total_operations': rows[0]['total_operations'] if rows else 0,
                'unique_users': rows[0]['unique_users'] if rows else 0,
                'error_count': rows[0]['error_count'] if rows else 0,
                'success_count': rows[0]['success_count'] if rows else 0,
                'operations_by_type': [
                    {'operation': r['operation'], 'count': r['operation_count']}
                    for r in rows
                ]
            }
```

**Integration with Catalog**:

```python
# core/catalog.py
from core.catalog_auditor import CatalogAuditor

class Catalog:
    def __init__(self):
        # existing init
        self.auditor = CatalogAuditor()

    def create_table(self, domain: Domain, database: Database, table: Table) -> str:
        start_time = time.time()
        resource_id = f"{domain.name}.{database.name}.{table.name}"

        try:
            result = self._create_table_impl(domain, database, table)

            # Log successful operation
            self.auditor.log_operation(
                operation='create_table',
                resource_type='table',
                resource_id=resource_id,
                user_id=None,  # TODO: Get from context
                status='success',
                duration_ms=int((time.time() - start_time) * 1000),
                metadata={
                    'field_count': len(table.fields),
                    'tier': database.quality.value
                }
            )

            return result
        except Exception as e:
            # Log failed operation
            self.auditor.log_operation(
                operation='create_table',
                resource_type='table',
                resource_id=resource_id,
                user_id=None,
                status='error',
                error_message=str(e),
                duration_ms=int((time.time() - start_time) * 1000)
            )
            raise
```

**API Endpoints**:

```python
# api/routes/catalog.py
@router.get("/audit/trail")
async def get_audit_trail(
    resource_id: Optional[str] = None,
    user_id: Optional[str] = None,
    operation: Optional[str] = None,
    limit: int = 100,
    offset: int = 0
):
    """Get audit trail with filters."""
    auditor = CatalogAuditor()
    return auditor.get_audit_trail(
        resource_id=resource_id,
        user_id=user_id,
        operation=operation,
        limit=limit,
        offset=offset
    )

@router.get("/audit/resource/{resource_id}")
async def get_resource_history(resource_id: str):
    """Get complete history for a resource."""
    auditor = CatalogAuditor()
    return auditor.get_resource_history(resource_id)

@router.get("/audit/statistics")
async def get_audit_statistics(
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None
):
    """Get audit statistics."""
    auditor = CatalogAuditor()
    return auditor.get_statistics(start_time, end_time)
```

**Value Add**:
- SOC2, GDPR, HIPAA compliance
- Security investigation capabilities
- User behavior analytics
- Accountability and governance

**Effort**: 3 days

---

### 1.3 Catalog Health Checks & Auto-Repair

**Problem**: No proactive detection of catalog inconsistencies.

**Solution**: Automated health checker with optional repair capabilities.

**Implementation**:

```python
# core/catalog_health.py
"""Catalog health monitoring and auto-repair."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
import logging

logger = logging.getLogger(__name__)


class IssueSeverity(Enum):
    """Severity levels for health issues."""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


@dataclass
class HealthIssue:
    """Represents a catalog health issue."""
    severity: IssueSeverity
    category: str
    resource_id: str
    description: str
    impact: str
    recommendation: str
    auto_repairable: bool = False
    metadata: Optional[dict] = None


@dataclass
class HealthCheckResult:
    """Result of health check."""
    check_name: str
    status: str  # healthy, degraded, unhealthy
    issues: list[HealthIssue]
    duration_ms: int
    timestamp: datetime


class CatalogHealthChecker:
    """Detect and optionally repair catalog issues."""

    def __init__(self, catalog):
        self.catalog = catalog

    def run_all_checks(self) -> list[HealthCheckResult]:
        """Run all health checks."""
        checks = [
            self.check_namespace_consistency,
            self.check_table_accessibility,
            self.check_bucket_reachability,
            self.check_snapshot_integrity,
            self.check_database_connectivity,
            self.check_orphaned_metadata
        ]

        results = []
        for check in checks:
            try:
                result = check()
                results.append(result)
            except Exception as e:
                logger.error(f"Health check failed: {check.__name__}: {e}")
                results.append(HealthCheckResult(
                    check_name=check.__name__,
                    status='unhealthy',
                    issues=[HealthIssue(
                        severity=IssueSeverity.CRITICAL,
                        category='check_failure',
                        resource_id='catalog',
                        description=f"Health check failed: {str(e)}",
                        impact="Cannot assess catalog health",
                        recommendation="Investigate health checker logs",
                        auto_repairable=False
                    )],
                    duration_ms=0,
                    timestamp=datetime.now()
                ))

        return results

    def check_namespace_consistency(self) -> HealthCheckResult:
        """Verify namespace properties match actual tables."""
        start_time = time.time()
        issues = []

        try:
            namespaces = self.catalog.list_namespaces()

            for ns in namespaces:
                props = self.catalog.get_namespace_properties(ns)
                tables = self.catalog.list_tables(ns)

                # Check if namespace has properties
                if not props:
                    issues.append(HealthIssue(
                        severity=IssueSeverity.WARNING,
                        category='missing_properties',
                        resource_id=ns,
                        description=f"Namespace {ns} has no properties",
                        impact="Missing metadata for namespace",
                        recommendation="Add namespace properties",
                        auto_repairable=True
                    ))

                # Check if empty namespace exists
                if len(tables) == 0:
                    issues.append(HealthIssue(
                        severity=IssueSeverity.INFO,
                        category='empty_namespace',
                        resource_id=ns,
                        description=f"Namespace {ns} has no tables",
                        impact="Unused namespace consuming resources",
                        recommendation="Consider removing if not needed",
                        auto_repairable=False
                    ))

            status = 'healthy'
            if any(i.severity == IssueSeverity.ERROR for i in issues):
                status = 'unhealthy'
            elif any(i.severity == IssueSeverity.WARNING for i in issues):
                status = 'degraded'

            return HealthCheckResult(
                check_name='namespace_consistency',
                status=status,
                issues=issues,
                duration_ms=int((time.time() - start_time) * 1000),
                timestamp=datetime.now()
            )
        except Exception as e:
            logger.error(f"Namespace consistency check failed: {e}")
            raise

    def check_table_accessibility(self) -> HealthCheckResult:
        """Verify all tables can be loaded."""
        start_time = time.time()
        issues = []

        try:
            all_tables = self.catalog.list_all_tables()

            for table_id in all_tables:
                try:
                    # Try to load table
                    table = self.catalog.get_table(table_id)

                    # Check if table has snapshots
                    if table.current_snapshot() is None:
                        issues.append(HealthIssue(
                            severity=IssueSeverity.WARNING,
                            category='no_snapshot',
                            resource_id=table_id,
                            description=f"Table {table_id} has no snapshots",
                            impact="Empty table with no data",
                            recommendation="Load data or drop table",
                            auto_repairable=False
                        ))
                except Exception as e:
                    issues.append(HealthIssue(
                        severity=IssueSeverity.ERROR,
                        category='inaccessible_table',
                        resource_id=table_id,
                        description=f"Cannot load table {table_id}: {str(e)}",
                        impact="Table is inaccessible to queries",
                        recommendation="Check S3 permissions and metadata",
                        auto_repairable=False
                    ))

            status = 'healthy'
            if any(i.severity == IssueSeverity.ERROR for i in issues):
                status = 'unhealthy'
            elif any(i.severity == IssueSeverity.WARNING for i in issues):
                status = 'degraded'

            return HealthCheckResult(
                check_name='table_accessibility',
                status=status,
                issues=issues,
                duration_ms=int((time.time() - start_time) * 1000),
                timestamp=datetime.now()
            )
        except Exception as e:
            logger.error(f"Table accessibility check failed: {e}")
            raise

    def check_bucket_reachability(self) -> HealthCheckResult:
        """Test connectivity to all configured buckets."""
        start_time = time.time()
        issues = []

        try:
            import boto3
            from botocore.exceptions import ClientError

            # Test default bucket
            s3_client = boto3.client(
                's3',
                endpoint_url=self.catalog.settings.s3.endpoint,
                aws_access_key_id=self.catalog.settings.s3.access_key,
                aws_secret_access_key=self.catalog.settings.s3.secret_key,
                region_name=self.catalog.settings.s3.region
            )

            try:
                s3_client.head_bucket(Bucket=self.catalog.settings.s3.bucket)
            except ClientError as e:
                issues.append(HealthIssue(
                    severity=IssueSeverity.CRITICAL,
                    category='bucket_unreachable',
                    resource_id=self.catalog.settings.s3.bucket,
                    description=f"Cannot access bucket: {str(e)}",
                    impact="Cannot read or write data",
                    recommendation="Check S3 credentials and network connectivity",
                    auto_repairable=False
                ))

            # TODO: Test multi-bucket configurations if enabled

            status = 'healthy' if not issues else 'unhealthy'

            return HealthCheckResult(
                check_name='bucket_reachability',
                status=status,
                issues=issues,
                duration_ms=int((time.time() - start_time) * 1000),
                timestamp=datetime.now()
            )
        except Exception as e:
            logger.error(f"Bucket reachability check failed: {e}")
            raise

    def check_snapshot_integrity(self) -> HealthCheckResult:
        """Verify snapshots reference valid manifests."""
        start_time = time.time()
        issues = []

        # TODO: Implement snapshot integrity check
        # This would verify manifest files exist in S3

        return HealthCheckResult(
            check_name='snapshot_integrity',
            status='healthy',
            issues=issues,
            duration_ms=int((time.time() - start_time) * 1000),
            timestamp=datetime.now()
        )

    def check_database_connectivity(self) -> HealthCheckResult:
        """Verify catalog database is accessible."""
        start_time = time.time()
        issues = []

        try:
            # Simple connectivity test
            with self.catalog.catalog._session_maker() as session:
                session.execute(text("SELECT 1"))
        except Exception as e:
            issues.append(HealthIssue(
                severity=IssueSeverity.CRITICAL,
                category='database_unreachable',
                resource_id='catalog_db',
                description=f"Cannot connect to catalog database: {str(e)}",
                impact="Catalog operations will fail",
                recommendation="Check PostgreSQL service and credentials",
                auto_repairable=False
            ))

        status = 'healthy' if not issues else 'unhealthy'

        return HealthCheckResult(
            check_name='database_connectivity',
            status=status,
            issues=issues,
            duration_ms=int((time.time() - start_time) * 1000),
            timestamp=datetime.now()
        )

    def check_orphaned_metadata(self) -> HealthCheckResult:
        """Find metadata entries without corresponding S3 files."""
        start_time = time.time()
        issues = []

        # TODO: Implement orphaned metadata detection
        # Would require S3 listing and comparison with catalog entries

        return HealthCheckResult(
            check_name='orphaned_metadata',
            status='healthy',
            issues=issues,
            duration_ms=int((time.time() - start_time) * 1000),
            timestamp=datetime.now()
        )

    def repair_issue(self, issue: HealthIssue, dry_run: bool = True) -> dict:
        """
        Attempt to repair a detected issue.

        Returns:
            Result dictionary with 'success', 'message', 'actions_taken'
        """
        if not issue.auto_repairable:
            return {
                'success': False,
                'message': 'Issue is not auto-repairable',
                'actions_taken': []
            }

        if issue.category == 'missing_properties':
            return self._repair_missing_properties(issue, dry_run)

        return {
            'success': False,
            'message': f'No repair handler for category: {issue.category}',
            'actions_taken': []
        }

    def _repair_missing_properties(self, issue: HealthIssue, dry_run: bool) -> dict:
        """Add default properties to namespace."""
        namespace = issue.resource_id

        if dry_run:
            return {
                'success': True,
                'message': f'Would add properties to {namespace}',
                'actions_taken': ['add_namespace_properties']
            }

        try:
            # Add default properties
            parts = namespace.split('.')
            domain = parts[0] if len(parts) > 0 else 'unknown'
            database = parts[1] if len(parts) > 1 else 'unknown'

            # This would need proper implementation
            # self.catalog._update_namespace_properties(...)

            return {
                'success': True,
                'message': f'Added properties to {namespace}',
                'actions_taken': ['add_namespace_properties']
            }
        except Exception as e:
            return {
                'success': False,
                'message': f'Failed to repair: {str(e)}',
                'actions_taken': []
            }
```

**API Endpoints**:

```python
# api/routes/catalog.py
@router.get("/health")
async def get_catalog_health():
    """Run all health checks."""
    checker = CatalogHealthChecker(catalog)
    results = checker.run_all_checks()

    # Determine overall health
    overall_status = 'healthy'
    for result in results:
        if result.status == 'unhealthy':
            overall_status = 'unhealthy'
            break
        elif result.status == 'degraded' and overall_status != 'unhealthy':
            overall_status = 'degraded'

    return {
        'overall_status': overall_status,
        'checks': [
            {
                'check_name': r.check_name,
                'status': r.status,
                'issue_count': len(r.issues),
                'duration_ms': r.duration_ms,
                'timestamp': r.timestamp.isoformat(),
                'issues': [
                    {
                        'severity': i.severity.value,
                        'category': i.category,
                        'resource_id': i.resource_id,
                        'description': i.description,
                        'impact': i.impact,
                        'recommendation': i.recommendation,
                        'auto_repairable': i.auto_repairable
                    }
                    for i in r.issues
                ]
            }
            for r in results
        ]
    }

@router.post("/health/repair")
async def repair_health_issue(
    issue_category: str,
    resource_id: str,
    dry_run: bool = True
):
    """Attempt to repair a health issue."""
    # This would lookup the issue and attempt repair
    pass
```

**Scheduled Health Checks**:

```python
# Schedule health checks to run nightly
scheduler.add_job(
    lambda: CatalogHealthChecker(catalog).run_all_checks(),
    'cron',
    hour=2,
    minute=0,
    id='catalog_health_checks'
)
```

**Value Add**:
- Prevent data loss from inconsistencies
- Proactive issue detection
- Reduce operational burden
- Build trust in catalog integrity

**Effort**: 7 days

---

### 1.4 Catalog Performance Profiling

**Problem**: No visibility into slow catalog operations.

**Solution**: Query profiling and slow query log.

**Implementation**:

```python
# core/catalog_profiler.py
"""Catalog operation performance profiling."""

from dataclasses import dataclass
from datetime import datetime
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class OperationProfile:
    """Profile data for a single operation."""
    operation_name: str
    start_time: datetime
    end_time: datetime
    duration_ms: int
    database_time_ms: int
    s3_time_ms: int
    serialization_time_ms: int
    resource_id: Optional[str] = None
    metadata: Optional[dict] = None


class CatalogProfiler:
    """Profile catalog operation performance."""

    def __init__(self, slow_query_threshold_ms: int = 1000):
        self.slow_query_threshold = slow_query_threshold_ms
        self.slow_queries = []  # Keep last 100
        self.max_slow_queries = 100

    def profile_operation(self, operation_name: str, resource_id: Optional[str] = None):
        """Context manager for profiling an operation."""
        return ProfileContext(self, operation_name, resource_id)

    def record_slow_query(self, profile: OperationProfile):
        """Record a slow query."""
        self.slow_queries.append(profile)

        # Keep only last N slow queries
        if len(self.slow_queries) > self.max_slow_queries:
            self.slow_queries = self.slow_queries[-self.max_slow_queries:]

        logger.warning(
            f"Slow catalog operation: {profile.operation_name} "
            f"took {profile.duration_ms}ms for {profile.resource_id}"
        )

    def get_slow_queries(self, limit: int = 10) -> list[OperationProfile]:
        """Get recent slow queries."""
        return sorted(
            self.slow_queries,
            key=lambda p: p.duration_ms,
            reverse=True
        )[:limit]


class ProfileContext:
    """Context manager for profiling."""

    def __init__(self, profiler: CatalogProfiler, operation_name: str, resource_id: Optional[str]):
        self.profiler = profiler
        self.operation_name = operation_name
        self.resource_id = resource_id
        self.start_time = None
        self.database_time_ms = 0
        self.s3_time_ms = 0
        self.serialization_time_ms = 0

    def __enter__(self):
        self.start_time = time.time()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        end_time = time.time()
        duration_ms = int((end_time - self.start_time) * 1000)

        profile = OperationProfile(
            operation_name=self.operation_name,
            start_time=datetime.fromtimestamp(self.start_time),
            end_time=datetime.fromtimestamp(end_time),
            duration_ms=duration_ms,
            database_time_ms=self.database_time_ms,
            s3_time_ms=self.s3_time_ms,
            serialization_time_ms=self.serialization_time_ms,
            resource_id=self.resource_id
        )

        # Record if slow
        if duration_ms > self.profiler.slow_query_threshold:
            self.profiler.record_slow_query(profile)

    def record_database_time(self, ms: int):
        """Record time spent in database operations."""
        self.database_time_ms += ms

    def record_s3_time(self, ms: int):
        """Record time spent in S3 operations."""
        self.s3_time_ms += ms

    def record_serialization_time(self, ms: int):
        """Record time spent serializing/deserializing."""
        self.serialization_time_ms += ms
```

**API Endpoint**:

```python
# api/routes/catalog.py
@router.get("/profiler/slow-queries")
async def get_slow_queries(limit: int = 10):
    """Get recent slow catalog operations."""
    return profiler.get_slow_queries(limit)
```

**Value Add**:
- Data-driven performance optimization
- Identify bottlenecks
- Troubleshoot slow operations
- SLA monitoring

**Effort**: 3 days

---

### Phase 1 Summary

**Total Effort**: 18 days
**Deliverables**:
- Prometheus metrics integration
- Audit log system
- Health check framework
- Performance profiler

**Value**: Production-ready, observable, debuggable catalog

---

## Phase 2: Enterprise Readiness (Months 2-3)

**Goal**: Multi-tenant, performant, safe catalog for enterprise use.
**Duration**: ~44 days
**Dependencies**: Phase 1 complete

### 2.1 Catalog-Level Access Control (RBAC)

**Effort**: 12 days

(Detailed implementation spec available upon request)

### 2.2 Query Optimization & Caching

**Effort**: 10 days

(Detailed implementation spec available upon request)

### 2.3 Catalog CLI & SDK

**Effort**: 12 days

(Detailed implementation spec available upon request)

### 2.4 Backup & Recovery

**Effort**: 10 days

(Detailed implementation spec available upon request)

---

## Phase 3: Market Differentiation (Months 4-5)

**Goal**: Features that competitors lack.
**Duration**: ~55 days
**Dependencies**: Phase 2 complete

### 3.1 Catalog Versioning & Time Travel

**Effort**: 20 days

(Detailed implementation spec available upon request)

### 3.2 Intelligent Recommendations (AI-Powered)

**Effort**: 20 days

(Detailed implementation spec available upon request)

### 3.3 Migration Tools (Hive/Glue Import)

**Effort**: 15 days

(Detailed implementation spec available upon request)

---

## Phase 4: Global Scale (Month 6+)

**Goal**: Enterprise-grade high availability.
**Duration**: ~25 days
**Dependencies**: Phase 3 complete

### 4.1 Multi-Region Replication

**Effort**: 25 days

(Detailed implementation spec available upon request)

---

## Success Metrics

### Technical KPIs
- **Catalog operation latency**: P95 < 100ms (currently varies)
- **Uptime**: 99.9% (with health checks + monitoring)
- **Query success rate**: > 99.5%
- **Audit coverage**: 100% of write operations logged

### Business KPIs
- **Time to onboard new tables**: < 2 minutes (with CLI)
- **Mean time to detect issues**: < 5 minutes (with health checks)
- **Mean time to resolve issues**: < 30 minutes (with profiling + audit logs)
- **Cost savings**: 20-30% storage costs (with AI recommendations)

### Adoption KPIs
- **Developer NPS**: Track CLI/SDK satisfaction
- **Support ticket reduction**: 50% fewer catalog-related issues
- **Migration rate**: 80% of new customers can self-migrate from Hive/Glue

---

## ROI Analysis

### Cost Avoidance
- **Reduced incidents**: $50K-$500K per outage avoided
- **Faster troubleshooting**: 10 hours/month saved × $150/hr = $18K/year
- **Storage optimization**: 25% reduction on $1M storage = $250K/year

### Revenue Enablement
- **Enterprise readiness**: Unlock $50K-$500K enterprise deals
- **Competitive wins**: Beat AWS Glue on features, win 20% more deals
- **Faster time-to-value**: Reduce sales cycle by 2-4 weeks

### Total Value
**Conservative estimate**: $500K/year
**Optimistic estimate**: $2M/year

**Investment**: ~$250K (7 months × 1 engineer at $150K fully loaded)

**ROI**: 2x - 8x in first year

---

## Risk Mitigation

### Technical Risks
- **PostgreSQL scalability**: Implement read replicas in Phase 4
- **Backward compatibility**: Feature flags for all new features
- **Performance regression**: Profiling + metrics catch issues early

### Adoption Risks
- **Learning curve**: Comprehensive docs + video tutorials
- **Migration effort**: Automated tools reduce friction
- **Feature overload**: Phased rollout with opt-in features

### Operational Risks
- **Database load**: Caching layer reduces pressure
- **Storage costs**: Monitoring prevents surprises
- **Support burden**: Self-service CLI + health checks reduce tickets

---

## Resource Requirements

### Engineering Team
- **Phase 1**: 1 senior backend engineer (1 month)
- **Phase 2**: 1 senior + 1 mid-level (2 months)
- **Phase 3**: 2 senior engineers (2 months)
- **Phase 4**: 1 infrastructure specialist + 1 senior (1 month)

### Infrastructure
- **PostgreSQL**: Potential upgrade for replication
- **Redis**: For caching layer (Phase 2)
- **S3**: No additional requirements
- **Monitoring**: Grafana dashboards (included)

---

## Go-to-Market Strategy

### Messaging
**Current**: "Self-hosted Iceberg catalog"
**Future**: "The intelligent enterprise data catalog—with all the features of AWS Glue, none of the vendor lock-in"

### Key Differentiators
1. **Only self-hosted catalog with versioning + AI insights**
2. **Multi-bucket routing for cost optimization**
3. **Enterprise-grade observability built-in**
4. **Zero vendor lock-in, runs anywhere**

### Target Personas
- **Engineering leaders** tired of AWS bills
- **Data platform teams** needing multi-tenant isolation
- **Regulated industries** requiring audit trails
- **Companies** migrating from Snowflake/Databricks to open lakehouse

---

## Conclusion

This roadmap transforms Catalyst's SQL Catalog from a commodity component into a **competitive differentiator**. The phased approach ensures continuous value delivery while managing risk.

**Key Takeaway**: By investing ~7 months of engineering effort, we create an enterprise-ready catalog that can compete head-to-head with AWS Glue while maintaining our open-source, vendor-neutral positioning.

**Next Steps**:
1. Review and approve Phase 1 scope
2. Allocate engineering resources
3. Begin implementation (Metrics → Audit → Health Checks → Profiling)
4. Launch internal alpha with baseball dataset
5. Gather feedback and iterate

---

**Document Owner**: Engineering Team
**Review Cadence**: Monthly during implementation
**Success Criteria**: All Phase 1 features shipped within 2 months
