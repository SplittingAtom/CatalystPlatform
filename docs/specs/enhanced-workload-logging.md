# Enhanced Workload Logging Specification

## Overview

This specification defines enhanced logging for the workload execution system, enabling traceability of workload operations by user, module, and event type with filtering capabilities.

## Problem Statement

The current workload system lacks:
1. **User attribution** - No tracking of which user triggered a workload
2. **Module context** - No record of which module initiated the workload
3. **Event logging** - No audit trail for workload lifecycle events
4. **Query capabilities** - No filtering/search for workload history

## Goals

- Track all workload lifecycle events with user and module context
- Enable filtering by user, module, event type, and time range
- Maintain audit trail for compliance and debugging
- Minimize performance impact on workload execution

---

## Data Model

### 1. Workload Table Changes

Add context fields to the existing `workloads` table:

```sql
ALTER TABLE workloads ADD COLUMN created_by UUID REFERENCES users(id);
ALTER TABLE workloads ADD COLUMN module VARCHAR(50);
ALTER TABLE workloads ADD COLUMN request_id UUID;  -- Correlation ID for tracing

CREATE INDEX idx_workloads_created_by ON workloads(created_by);
CREATE INDEX idx_workloads_module ON workloads(module);
CREATE INDEX idx_workloads_created_at ON workloads(created_at);
```

### 2. Workload Log Table

New table for event logging:

```sql
CREATE TABLE workload_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Workload reference
    workload_id UUID NOT NULL REFERENCES workloads(workload_id) ON DELETE CASCADE,

    -- Context
    user_id UUID REFERENCES users(id),
    service_account_id UUID REFERENCES service_accounts(id),
    module VARCHAR(50) NOT NULL,

    -- Event details
    event_type VARCHAR(50) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    details JSONB,

    -- Metadata
    ip_address INET,
    user_agent TEXT,
    request_id UUID,  -- Correlation ID

    -- Timing
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes for common query patterns
CREATE INDEX idx_workload_logs_workload_id ON workload_logs(workload_id);
CREATE INDEX idx_workload_logs_user_id ON workload_logs(user_id);
CREATE INDEX idx_workload_logs_module ON workload_logs(module);
CREATE INDEX idx_workload_logs_event_type ON workload_logs(event_type);
CREATE INDEX idx_workload_logs_severity ON workload_logs(severity);
CREATE INDEX idx_workload_logs_created_at ON workload_logs(created_at DESC);
CREATE INDEX idx_workload_logs_user_module ON workload_logs(user_id, module);
CREATE INDEX idx_workload_logs_module_created ON workload_logs(module, created_at DESC);
```

### 3. Event Types

```python
class WorkloadLogEventType(str, Enum):
    # Lifecycle events
    CREATED = "created"              # Workload created
    DISPATCHED = "dispatched"        # Sent to reactor
    STARTED = "started"              # Reactor began processing
    PROGRESS = "progress"            # Progress update received
    COMPLETED = "completed"          # Successfully finished
    FAILED = "failed"                # Execution failed
    TIMEOUT = "timeout"              # Timed out
    CANCELLED = "cancelled"          # User cancelled

    # Retry events
    RETRY_SCHEDULED = "retry_scheduled"  # Scheduled for retry
    RETRY_STARTED = "retry_started"      # Retry attempt began

    # Reactor events
    REACTOR_ASSIGNED = "reactor_assigned"    # Assigned to specific reactor
    REACTOR_REASSIGNED = "reactor_reassigned"  # Moved to different reactor
    REACTOR_UNAVAILABLE = "reactor_unavailable"  # No reactor available

    # Error events
    VALIDATION_ERROR = "validation_error"  # Input validation failed
    DISPATCH_ERROR = "dispatch_error"      # Failed to dispatch
    CALLBACK_ERROR = "callback_error"      # Callback processing failed
```

### 4. Severity Levels

```python
class LogSeverity(str, Enum):
    DEBUG = "debug"      # Detailed diagnostic info
    INFO = "info"        # Normal operational events
    WARNING = "warning"  # Potential issues
    ERROR = "error"      # Execution failures
    CRITICAL = "critical"  # System-level failures
```

---

## Pydantic Models

### Request Models

```python
class WorkloadLogFilter(BaseModel):
    """Filters for querying workload logs."""
    user_id: Optional[UUID] = None
    module: Optional[str] = None
    workload_id: Optional[UUID] = None
    event_types: Optional[list[WorkloadLogEventType]] = None
    severities: Optional[list[LogSeverity]] = None
    from_date: Optional[datetime] = None
    to_date: Optional[datetime] = None
    search: Optional[str] = None  # Full-text search in message/details

class WorkloadLogQuery(BaseModel):
    """Query parameters for workload log listing."""
    filters: WorkloadLogFilter = Field(default_factory=WorkloadLogFilter)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=500)
    sort_by: str = Field(default="created_at")
    sort_order: Literal["asc", "desc"] = "desc"
```

### Response Models

```python
class WorkloadLogEntry(BaseModel):
    """Single workload log entry."""
    id: UUID
    workload_id: UUID
    user_id: Optional[UUID]
    user_email: Optional[str]  # Joined from users table
    service_account_id: Optional[UUID]
    service_account_name: Optional[str]  # Joined from service_accounts
    module: str
    event_type: WorkloadLogEventType
    severity: LogSeverity
    message: str
    details: Optional[dict]
    ip_address: Optional[str]
    request_id: Optional[UUID]
    created_at: datetime

class WorkloadLogList(BaseModel):
    """Paginated list of workload logs."""
    items: list[WorkloadLogEntry]
    total: int
    page: int
    page_size: int
    total_pages: int

class WorkloadLogStats(BaseModel):
    """Aggregated statistics for workload logs."""
    total_events: int
    by_event_type: dict[str, int]
    by_severity: dict[str, int]
    by_module: dict[str, int]
    by_user: list[dict]  # [{user_id, email, count}]
    time_range: dict[str, datetime]  # {from, to}
```

---

## API Endpoints

### List Workload Logs

```
GET /reactors/workloads/logs
```

Query parameters:
| Parameter | Type | Description |
|-----------|------|-------------|
| `user_id` | UUID | Filter by user ID |
| `module` | string | Filter by module name |
| `workload_id` | UUID | Filter by workload ID |
| `event_type` | string[] | Filter by event types (comma-separated) |
| `severity` | string[] | Filter by severities (comma-separated) |
| `from_date` | datetime | Start of time range (ISO 8601) |
| `to_date` | datetime | End of time range (ISO 8601) |
| `search` | string | Full-text search in message/details |
| `page` | int | Page number (default: 1) |
| `page_size` | int | Items per page (default: 50, max: 500) |
| `sort_by` | string | Sort field (default: created_at) |
| `sort_order` | string | asc or desc (default: desc) |

Response:
```json
{
  "items": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440001",
      "workload_id": "550e8400-e29b-41d4-a716-446655440000",
      "user_id": "123e4567-e89b-12d3-a456-426614174000",
      "user_email": "alice@example.com",
      "service_account_id": null,
      "service_account_name": null,
      "module": "wrangling",
      "event_type": "completed",
      "severity": "info",
      "message": "Workload completed successfully",
      "details": {
        "duration_ms": 1250,
        "rows_processed": 50000,
        "reactor_id": "reactor-001"
      },
      "ip_address": "192.168.1.100",
      "request_id": "req-abc123",
      "created_at": "2026-01-25T10:30:00Z"
    }
  ],
  "total": 150,
  "page": 1,
  "page_size": 50,
  "total_pages": 3
}
```

### Get Logs for Specific Workload

```
GET /reactors/workloads/{workload_id}/logs
```

Returns all log entries for a specific workload, sorted by creation time.

### Get Workload Log Statistics

```
GET /reactors/workloads/logs/stats
```

Query parameters: Same filters as list endpoint (excluding pagination).

Response:
```json
{
  "total_events": 15000,
  "by_event_type": {
    "created": 5000,
    "dispatched": 4950,
    "completed": 4500,
    "failed": 450,
    "timeout": 100
  },
  "by_severity": {
    "info": 14000,
    "warning": 500,
    "error": 450,
    "critical": 50
  },
  "by_module": {
    "wrangling": 8000,
    "query": 4000,
    "scheduler": 3000
  },
  "by_user": [
    {"user_id": "...", "email": "alice@example.com", "count": 5000},
    {"user_id": "...", "email": "bob@example.com", "count": 3000}
  ],
  "time_range": {
    "from": "2026-01-01T00:00:00Z",
    "to": "2026-01-25T23:59:59Z"
  }
}
```

---

## Implementation Details

### 1. Context Capture

Modify `WorkloadCreate` to accept optional context:

```python
class WorkloadCreate(BaseModel):
    # ... existing fields ...

    # Context (populated by API layer, not client)
    _user_id: Optional[UUID] = PrivateAttr(default=None)
    _module: Optional[str] = PrivateAttr(default=None)
    _request_id: Optional[UUID] = PrivateAttr(default=None)
    _ip_address: Optional[str] = PrivateAttr(default=None)
```

### 2. Logging Service

Create `WorkloadLogService` for consistent logging:

```python
class WorkloadLogService:
    def __init__(self, repository: WorkloadLogRepository):
        self.repository = repository

    def log(
        self,
        workload_id: UUID,
        event_type: WorkloadLogEventType,
        message: str,
        *,
        user_id: Optional[UUID] = None,
        service_account_id: Optional[UUID] = None,
        module: str = "unknown",
        severity: LogSeverity = LogSeverity.INFO,
        details: Optional[dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[UUID] = None,
    ) -> None:
        """Log a workload event."""
        self.repository.create_log(
            workload_id=workload_id,
            user_id=user_id,
            service_account_id=service_account_id,
            module=module,
            event_type=event_type,
            severity=severity,
            message=message,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

    def log_created(self, workload: Workload, context: RequestContext) -> None:
        """Log workload creation."""
        self.log(
            workload_id=workload.workload_id,
            event_type=WorkloadLogEventType.CREATED,
            message=f"Workload created: {workload.job_type}",
            user_id=context.user_id,
            service_account_id=context.service_account_id,
            module=context.module,
            details={
                "job_type": workload.job_type,
                "priority": workload.priority,
                "input_type": workload.input.type if workload.input else None,
            },
            ip_address=context.ip_address,
            request_id=context.request_id,
        )

    def log_dispatched(self, workload_id: UUID, reactor_id: str) -> None:
        """Log workload dispatch to reactor."""
        self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.DISPATCHED,
            message=f"Dispatched to reactor {reactor_id}",
            details={"reactor_id": reactor_id},
        )

    def log_completed(
        self,
        workload_id: UUID,
        duration_ms: int,
        rows_processed: Optional[int],
        metrics: Optional[dict],
    ) -> None:
        """Log successful completion."""
        self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.COMPLETED,
            message="Workload completed successfully",
            details={
                "duration_ms": duration_ms,
                "rows_processed": rows_processed,
                "metrics": metrics,
            },
        )

    def log_failed(
        self,
        workload_id: UUID,
        error: str,
        retry_count: int,
        max_retries: int,
    ) -> None:
        """Log workload failure."""
        self.log(
            workload_id=workload_id,
            event_type=WorkloadLogEventType.FAILED,
            message=f"Workload failed: {error}",
            severity=LogSeverity.ERROR,
            details={
                "error": error,
                "retry_count": retry_count,
                "max_retries": max_retries,
                "will_retry": retry_count < max_retries,
            },
        )
```

### 3. Request Context Propagation

Add context extraction middleware:

```python
@dataclass
class RequestContext:
    user_id: Optional[UUID]
    service_account_id: Optional[UUID]
    module: str
    ip_address: Optional[str]
    user_agent: Optional[str]
    request_id: UUID

def get_request_context(request: Request) -> RequestContext:
    """Extract context from the current request."""
    user = getattr(request.state, 'user', None)
    return RequestContext(
        user_id=user.id if user and not user.is_service_account else None,
        service_account_id=user.id if user and user.is_service_account else None,
        module=getattr(request.state, 'module', 'unknown'),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get('user-agent'),
        request_id=uuid4(),  # Or extract from X-Request-ID header
    )
```

### 4. Integration Points

Modify these locations to add logging:

| Location | Events to Log |
|----------|--------------|
| `POST /reactors/workloads` | CREATED |
| `WorkloadDispatcher.dispatch()` | DISPATCHED, REACTOR_ASSIGNED, REACTOR_UNAVAILABLE |
| `POST /reactors/callback/progress` | PROGRESS, STARTED |
| `POST /reactors/callback/complete` | COMPLETED, FAILED, TIMEOUT |
| `DELETE /reactors/workloads/{id}` | CANCELLED |
| Retry logic | RETRY_SCHEDULED, RETRY_STARTED |

---

## Repository Layer

### WorkloadLogRepository

```python
class WorkloadLogRepository(BaseRepository):
    def create_log(
        self,
        workload_id: UUID,
        event_type: WorkloadLogEventType,
        message: str,
        module: str,
        severity: LogSeverity = LogSeverity.INFO,
        user_id: Optional[UUID] = None,
        service_account_id: Optional[UUID] = None,
        details: Optional[dict] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        request_id: Optional[UUID] = None,
    ) -> UUID:
        """Create a new workload log entry."""
        cursor = self._get_cursor()
        cursor.execute(
            """
            INSERT INTO workload_logs
            (workload_id, user_id, service_account_id, module, event_type,
             severity, message, details, ip_address, user_agent, request_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (workload_id, user_id, service_account_id, module, event_type.value,
             severity.value, message, json.dumps(details), ip_address,
             user_agent, request_id)
        )
        return cursor.fetchone()[0]

    def list_logs(
        self,
        filters: WorkloadLogFilter,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[dict], int]:
        """List workload logs with filtering and pagination."""
        conditions = []
        params = []

        if filters.user_id:
            conditions.append("wl.user_id = %s")
            params.append(filters.user_id)

        if filters.module:
            conditions.append("wl.module = %s")
            params.append(filters.module)

        if filters.workload_id:
            conditions.append("wl.workload_id = %s")
            params.append(filters.workload_id)

        if filters.event_types:
            conditions.append("wl.event_type = ANY(%s)")
            params.append([e.value for e in filters.event_types])

        if filters.severities:
            conditions.append("wl.severity = ANY(%s)")
            params.append([s.value for s in filters.severities])

        if filters.from_date:
            conditions.append("wl.created_at >= %s")
            params.append(filters.from_date)

        if filters.to_date:
            conditions.append("wl.created_at <= %s")
            params.append(filters.to_date)

        if filters.search:
            conditions.append(
                "(wl.message ILIKE %s OR wl.details::text ILIKE %s)"
            )
            search_pattern = f"%{filters.search}%"
            params.extend([search_pattern, search_pattern])

        where_clause = " AND ".join(conditions) if conditions else "1=1"

        # Count query
        cursor = self._get_cursor()
        cursor.execute(
            f"SELECT COUNT(*) FROM workload_logs wl WHERE {where_clause}",
            params
        )
        total = cursor.fetchone()[0]

        # Data query with joins
        offset = (page - 1) * page_size
        cursor.execute(
            f"""
            SELECT
                wl.id, wl.workload_id, wl.user_id, u.email as user_email,
                wl.service_account_id, sa.name as service_account_name,
                wl.module, wl.event_type, wl.severity, wl.message,
                wl.details, wl.ip_address, wl.request_id, wl.created_at
            FROM workload_logs wl
            LEFT JOIN users u ON wl.user_id = u.id
            LEFT JOIN service_accounts sa ON wl.service_account_id = sa.id
            WHERE {where_clause}
            ORDER BY wl.{sort_by} {sort_order}
            LIMIT %s OFFSET %s
            """,
            params + [page_size, offset]
        )

        rows = cursor.fetchall()
        columns = [desc[0] for desc in cursor.description]
        items = [dict(zip(columns, row)) for row in rows]

        return items, total

    def get_stats(self, filters: WorkloadLogFilter) -> dict:
        """Get aggregated statistics for workload logs."""
        # Build filter conditions (same as list_logs)
        conditions, params = self._build_filter_conditions(filters)
        where_clause = " AND ".join(conditions) if conditions else "1=1"

        cursor = self._get_cursor()

        # Total and by event type
        cursor.execute(
            f"""
            SELECT
                COUNT(*) as total,
                jsonb_object_agg(event_type, cnt) as by_event_type
            FROM (
                SELECT event_type, COUNT(*) as cnt
                FROM workload_logs wl
                WHERE {where_clause}
                GROUP BY event_type
            ) sub
            """,
            params
        )
        result = cursor.fetchone()

        # Additional aggregations...
        return {
            "total_events": result[0],
            "by_event_type": result[1] or {},
            # ... other stats
        }
```

---

## Data Retention

### Retention Policy

```sql
-- Create retention policy function
CREATE OR REPLACE FUNCTION cleanup_old_workload_logs()
RETURNS void AS $$
BEGIN
    -- Delete logs older than 90 days (configurable)
    DELETE FROM workload_logs
    WHERE created_at < NOW() - INTERVAL '90 days';

    -- Keep summary stats in a separate table for longer retention
    INSERT INTO workload_log_daily_stats (date, module, event_type, count)
    SELECT
        DATE(created_at) as date,
        module,
        event_type,
        COUNT(*)
    FROM workload_logs
    WHERE created_at < NOW() - INTERVAL '90 days'
    AND created_at >= NOW() - INTERVAL '91 days'
    GROUP BY DATE(created_at), module, event_type
    ON CONFLICT (date, module, event_type) DO NOTHING;
END;
$$ LANGUAGE plpgsql;

-- Schedule daily cleanup (via pg_cron or application scheduler)
```

### Configuration

Add to `app_config`:

```json
{
  "workload_logs": {
    "retention_days": 90,
    "max_details_size_kb": 64,
    "enable_request_body_logging": false
  }
}
```

---

## UI Integration

### Logs Viewer Component

The workload logs should integrate with the existing logs viewer:

1. **Filter Panel**
   - User dropdown (searchable)
   - Module multi-select
   - Event type multi-select
   - Severity checkboxes
   - Date range picker

2. **Log List**
   - Timestamp, user, module, event, message columns
   - Expandable row for details JSON
   - Click to view full workload

3. **Stats Dashboard**
   - Event type distribution chart
   - Module breakdown pie chart
   - User activity timeline
   - Error rate trend

---

## Migration Plan

### Phase 1: Schema Changes
1. Add columns to `workloads` table
2. Create `workload_logs` table
3. Create indexes

### Phase 2: Backend Implementation
1. Create `WorkloadLogRepository`
2. Create `WorkloadLogService`
3. Add context extraction to routes
4. Integrate logging at all event points

### Phase 3: API Endpoints
1. Implement list/filter endpoint
2. Implement stats endpoint
3. Add to OpenAPI documentation

### Phase 4: UI Integration
1. Add logs tab to workload details
2. Create workload logs page
3. Add filters and stats views

---

## Security Considerations

1. **Access Control**: Require `READER` access to `logs` module
2. **PII Protection**: Don't log sensitive data in details
3. **Rate Limiting**: Apply rate limits to log queries
4. **Audit of Audits**: Log access to sensitive audit data

---

## Performance Considerations

1. **Async Logging**: Queue log writes to avoid blocking workload execution
2. **Batch Inserts**: Group multiple log entries in single transaction
3. **Index Strategy**: Composite indexes for common filter combinations
4. **Partitioning**: Consider time-based partitioning for large deployments
5. **Connection Pooling**: Use separate pool for log writes

---

## Open Questions

1. Should progress events be logged (high volume) or just start/complete?
2. Should we expose a streaming endpoint for real-time log tailing?
3. What is the expected log volume for capacity planning?
4. Should module filter support regex/wildcard matching?
