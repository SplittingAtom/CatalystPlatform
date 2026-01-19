# Catalyst Data Platform - Architectural Analysis & Recommendations

**Date:** 2026-01-18
**Agent:** architect
**Status:** Complete

---

## Executive Summary

The Catalyst Data Platform is a well-structured self-service data platform for managing Apache Iceberg tables on S3-compatible storage. The codebase demonstrates good separation of concerns and uses modern technology choices. However, there are several areas for improvement across architecture, security, scalability, and developer experience.

---

## 1. Architecture & Design Patterns

### Current Strengths

1. **Clear separation between API routes and core business logic** - The `/api/routes/` and `/core/` directories properly separate HTTP concerns from domain logic.

2. **Domain-driven hierarchy** - The Domain -> Database -> Table -> Field model is clean and intuitive for data platform users.

3. **Immutable-style operations in Polars wrangling** - Each operation returns a new DataFrame rather than mutating in place.

4. **Pydantic models for type safety** - Strong typing in `/models/wrangling.py` with 50+ operation configs.

### Anti-Patterns & Issues

**CRITICAL: Global Mutable State for Catalog**

Location: `/home/ansible/projects/catalyst/api/routes/*.py` (all route files)

```python
_catalog: Optional[Catalog] = None

def get_catalog() -> Catalog:
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog
```

This pattern is duplicated in 6 different route files. This creates:
- Race conditions in multi-threaded contexts
- Difficult testing (requires global state manipulation)
- Tight coupling between routes and catalog instance

**Recommendation**: Use FastAPI's dependency injection system:

```python
# In api/dependencies.py
from functools import lru_cache

@lru_cache
def get_catalog() -> Catalog:
    return Catalog()

# In routes
from fastapi import Depends
from api.dependencies import get_catalog

@router.get("/tables")
def list_tables(catalog: Catalog = Depends(get_catalog)):
    ...
```

**MEDIUM: Code Duplication in Route Files**

The `sanitize_for_json()` function is duplicated in:
- `/home/ansible/projects/catalyst/api/main.py`
- `/home/ansible/projects/catalyst/core/query.py`

**MEDIUM: Missing Repository Pattern**

Location: `/home/ansible/projects/catalyst/core/catalog.py`

The `Catalog` class mixes:
- Low-level Iceberg catalog operations
- High-level domain logic (creating namespaces from models)
- Schema conversion utilities

**Recommendation**: Split into:
- `CatalogRepository` - Pure Iceberg operations
- `TableService` - Business logic for table management
- `SchemaConverter` - Type conversion utilities

---

## 2. Code Organization

### Current Structure Assessment

**Backend (Good)**
- `/api/routes/` - Well-organized by feature
- `/core/` - Business logic separation
- `/models/` - Clear domain models
- `/config/` - Centralized configuration

**Frontend (Needs Work)**
- `/ui/src/components/` - Feature-organized but components are large
- Missing `/ui/src/hooks/` for custom hooks
- Missing `/ui/src/types/` index file has no types

### Recommendations

**Split Large Components**

Location: `/home/ansible/projects/catalyst/ui/src/components/wrangling/wrangling-tab.tsx` (343 lines)

This component handles:
- Table selection
- Session management
- Filter configuration
- Data preview
- Code generation display

**Recommendation**: Split into:
```
wrangling/
  wrangling-tab.tsx          # Container/orchestrator
  table-selector.tsx         # Source table dropdown
  session-controls.tsx       # Start/Undo/Reset/Code buttons
  filter-builder.tsx         # Filter configuration form
  operations-list.tsx        # Applied operations display
  data-preview.tsx           # Results table
  code-viewer.tsx            # Generated code display
```

**Create Custom Hooks**

Extract state management logic into reusable hooks:

```typescript
// ui/src/hooks/useWranglingSession.ts
export function useWranglingSession(sourceTable: string) {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [schema, setSchema] = useState<Schema[]>([]);
  // ... session management logic

  return { sessionId, schema, startSession, undo, reset, ... };
}
```

**Add Type Definitions**

Location: `/home/ansible/projects/catalyst/ui/src/types/` is empty.

Create shared types that mirror backend models:

```typescript
// ui/src/types/index.ts
export interface Operation {
  id?: string;
  type: OperationType;
  config: Record<string, unknown>;
  enabled: boolean;
}

export type OperationType =
  | 'filter' | 'select' | 'head' | 'tail'
  | 'sort' | 'group_by' | 'join' // ... etc
```

---

## 3. API Design

### Current Strengths

- RESTful resource naming (`/tables`, `/namespaces`, `/data`)
- Consistent response formats
- Good use of query parameters vs. body params
- Proper HTTP status codes

### Issues & Recommendations

**MEDIUM: Inconsistent Response Envelope**

Some endpoints return:
```json
{ "tables": [...] }
```

Others return:
```json
{ "success": true, "data": {...}, "error": null }
```

**Recommendation**: Standardize on a single response format:

```python
# models/responses.py
class ApiResponse(BaseModel, Generic[T]):
    success: bool
    data: Optional[T] = None
    error: Optional[str] = None
    meta: Optional[dict] = None
```

**MEDIUM: Missing Pagination in List Endpoints**

Location: `/home/ansible/projects/catalyst/api/routes/tables.py`

```python
@router.get("/")
def list_all_tables():
    return {"tables": get_catalog().list_all_tables()}
```

With thousands of tables, this will timeout.

**Recommendation**: Add pagination:

```python
@router.get("/")
def list_all_tables(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None
):
    ...
```

**LOW: Deprecated Event Handler**

Location: `/home/ansible/projects/catalyst/api/main.py`

```python
@app.on_event("startup")
async def startup_event():
    get_catalog()
```

`@app.on_event` is deprecated in FastAPI.

**Recommendation**: Use lifespan context manager:

```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    get_catalog()
    yield
    # Shutdown (cleanup)

app = FastAPI(lifespan=lifespan)
```

---

## 4. Frontend Architecture

### Current Strengths

- Modern stack (Next.js 15, React 19, Tailwind CSS)
- Good use of shadcn/ui components
- Dark/light theme support
- Typed API client

### Issues & Recommendations

**HIGH: No Error Boundaries**

Location: All components in `/home/ansible/projects/catalyst/ui/src/components/`

If any API call fails or component crashes, the entire app may break.

**Recommendation**: Add error boundaries:

```tsx
// components/error-boundary.tsx
'use client';

export function ErrorBoundary({ children, fallback }) {
  // Implement using React error boundary pattern
}

// In layout.tsx
<ErrorBoundary fallback={<ErrorFallback />}>
  <TabsContent>
    <CatalogTab />
  </TabsContent>
</ErrorBoundary>
```

**MEDIUM: No Loading States / Skeletons**

Location: `/home/ansible/projects/catalyst/ui/src/components/catalog/catalog-tab.tsx`

```tsx
{loading ? (
  <div className="text-center py-8 text-muted-foreground">Loading...</div>
) : (...)}
```

Plain text "Loading..." is poor UX.

**Recommendation**: Use skeleton components:

```tsx
import { Skeleton } from "@/components/ui/skeleton"

{loading && (
  <div className="space-y-2">
    <Skeleton className="h-4 w-full" />
    <Skeleton className="h-4 w-3/4" />
    <Skeleton className="h-4 w-1/2" />
  </div>
)}
```

**MEDIUM: Missing Data Fetching Library**

Location: `/home/ansible/projects/catalyst/ui/src/lib/api.ts`

Manual `useState` + `useEffect` for data fetching leads to:
- No caching
- No automatic revalidation
- Manual loading/error state management

**Recommendation**: Use TanStack Query (React Query):

```tsx
// hooks/useTableSchema.ts
import { useQuery } from '@tanstack/react-query';

export function useTableSchema(namespace: string, table: string) {
  return useQuery({
    queryKey: ['tableSchema', namespace, table],
    queryFn: () => getTableSchema(namespace, table),
    staleTime: 5 * 60 * 1000, // 5 minutes
  });
}
```

---

## 5. Performance Bottlenecks

### HIGH: SQL Query Loads ALL Tables into Memory

Location: `/home/ansible/projects/catalyst/core/query.py` (lines 58-104)

```python
def query_sql(catalog: Catalog, sql: str) -> pa.Table:
    con = duckdb.connect()

    # Register ALL tables from the catalog with DuckDB
    for namespace in catalog.list_namespaces():
        for table_name in catalog.list_tables(namespace):
            full_name = f"{namespace}.{table_name}"
            table = catalog.get_table(full_name)
            arrow_table = table.scan().to_arrow()  # LOADS ENTIRE TABLE
            con.register(sql_name, arrow_table)
```

This loads **every table in the catalog** into memory for every SQL query.

**Recommendation**: Parse SQL to identify referenced tables, load only those:

```python
import sqlparse

def extract_table_references(sql: str) -> set[str]:
    parsed = sqlparse.parse(sql)[0]
    # Extract table names from FROM, JOIN clauses
    ...

def query_sql(catalog: Catalog, sql: str) -> pa.Table:
    referenced_tables = extract_table_references(sql)

    for table_name in referenced_tables:
        # Only load referenced tables
        ...
```

### MEDIUM: Session Manager Stores Full DataFrames

Location: `/home/ansible/projects/catalyst/core/polars_wrangling/session.py`

```python
@dataclass
class HistoryEntry:
    df: pl.DataFrame  # Full copy for each undo state
    operations: list[Operation]
```

For large tables, this consumes massive memory (N copies for N undo states).

**Recommendation**: Store operations only, replay from checkpoint:

```python
@dataclass
class WranglingSession:
    original_df: pl.DataFrame
    checkpoints: list[tuple[int, pl.DataFrame]]  # Periodic checkpoints
    operations: list[Operation]

    def undo(self):
        # Replay from last checkpoint
        ...
```

### MEDIUM: No Query Result Caching

Location: Data exploration endpoints load full tables repeatedly.

**Recommendation**: Add Redis caching for:
- Table schemas (rarely change)
- Row counts
- Column statistics
- Query results (with TTL)

---

## 6. Security Analysis

### CRITICAL: Hardcoded Credentials in Source Code

Location: `/home/ansible/projects/catalyst/config/settings.py`

```python
@dataclass
class S3Config:
    endpoint: str = "http://192.168.1.5:9000"
    access_key: str = "dsuplNb1oTtnVGwi"
    secret_key: str = "wjaCtGTfRbz9WgSRuVu7A1sQgnN6OItE"
```

These should NEVER be in source code.

**Recommendation**:
1. Remove default credentials immediately
2. Require environment variables:

```python
@dataclass
class S3Config:
    endpoint: str = field(default_factory=lambda: os.environ["S3_ENDPOINT"])
    access_key: str = field(default_factory=lambda: os.environ["S3_ACCESS_KEY"])
    secret_key: str = field(default_factory=lambda: os.environ["S3_SECRET_KEY"])
```

### HIGH: No Authentication/Authorization

Location: All API endpoints are public.

**Recommendation**: Implement authentication:
1. **Phase 1**: API key authentication for internal use
2. **Phase 2**: OAuth2/OIDC with JWT tokens
3. **Phase 3**: RBAC (Role-Based Access Control) per domain/table

### HIGH: Arbitrary Code Execution Risk

Location: `/home/ansible/projects/catalyst/core/polars_wrangling/executor.py`

```python
def _parse_expression(self, expr_str: str) -> pl.Expr:
    safe_namespace: dict[str, Any] = {
        "col": pl.col,
        "pl": pl,  # DANGER: Full Polars namespace exposed
    }

    try:
        result = eval(expr_str, {"__builtins__": {}}, safe_namespace)
```

While `__builtins__` is removed, `pl` gives access to potentially dangerous operations.

**Recommendation**:
1. Create explicit whitelist of allowed Polars functions
2. Use AST parsing instead of `eval()`
3. Add expression length limits

### MEDIUM: CORS Allows All Origins

Location: `/home/ansible/projects/catalyst/api/main.py`

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
```

**Recommendation**: Restrict to known origins:

```python
ALLOWED_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    ...
)
```

### MEDIUM: No Input Validation on File Uploads

Location: `/home/ansible/projects/catalyst/api/routes/ingestion.py`

No limits on:
- File size
- Number of files in bulk upload
- Content type validation

**Recommendation**:

```python
MAX_FILE_SIZE = 100 * 1024 * 1024  # 100MB
MAX_FILES = 20

@router.post("/bulk")
async def bulk_import(
    files: list[UploadFile] = File(...),
):
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"Max {MAX_FILES} files allowed")

    for file in files:
        if file.size > MAX_FILE_SIZE:
            raise HTTPException(400, f"File {file.filename} exceeds size limit")
```

### LOW: API Ingestion SSRF Risk

Location: `/home/ansible/projects/catalyst/api/routes/ingestion.py`

```python
async with httpx.AsyncClient(timeout=30.0) as client:
    response = await client.get(request.url, headers=request.headers or {})
```

Users can provide arbitrary URLs, enabling Server-Side Request Forgery.

**Recommendation**: Add URL validation:

```python
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "169.254.169.254", "metadata.google.internal"}

def validate_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ValueError("Invalid URL scheme")
    if parsed.hostname in BLOCKED_HOSTS:
        raise ValueError("Blocked host")
```

---

## 7. Scalability Analysis

### Current Architecture Limitations

| Component | Current Limit | Breaking Point |
|-----------|--------------|----------------|
| SQLite Catalog | Single-writer | 10+ concurrent writers |
| In-memory Sessions | Memory-bound | 50+ concurrent sessions |
| DuckDB SQL | Loads all tables | 100+ tables |
| No caching | Every request hits storage | 100+ req/sec |

### Scaling Roadmap

**Phase 1: 10K Users (Current → 3 months)**
- Add Redis for session storage and caching
- Implement connection pooling for catalog
- Add API rate limiting
- Add request queuing for heavy operations

**Phase 2: 100K Users (3-6 months)**
- Replace SQLite catalog with PostgreSQL
- Add read replicas for catalog
- Implement CDN for static assets
- Add background job queue (Celery/Dramatiq)

**Phase 3: 1M Users (6-12 months)**
- Move to distributed catalog (Apache Polaris/Nessie)
- Kubernetes deployment with horizontal scaling
- Event-driven architecture for ingestion
- Multi-region deployment

---

## 8. Developer Experience

### Testing Coverage

**CRITICAL: Minimal Test Coverage**

Current tests: Only `/tests/unit/test_domain.py` (180 lines)

Missing tests for:
- API routes (0% coverage)
- Core catalog operations (0% coverage)
- Polars wrangling (0% coverage)
- Frontend components (0% coverage)

**Recommendation**: Achieve 80% minimum coverage:

1. **Unit Tests** (Priority 1):
```python
# tests/unit/test_catalog.py
# tests/unit/test_ingestion.py
# tests/unit/test_query.py
# tests/unit/test_polars_executor.py
```

2. **Integration Tests** (Priority 2):
```python
# tests/integration/test_api_tables.py
# tests/integration/test_api_ingestion.py
# tests/integration/test_api_query.py
```

3. **E2E Tests** (Priority 3):
```typescript
// ui/e2e/catalog.spec.ts
// ui/e2e/ingestion.spec.ts
// ui/e2e/wrangling.spec.ts
```

### Documentation

**Missing**:
- API documentation (OpenAPI/Swagger is auto-generated but undocumented)
- Architecture decision records (ADRs)
- Deployment guide
- Contributing guidelines

### Development Tooling

**Recommendation**: Add:
- Pre-commit hooks (Black, isort, mypy)
- GitHub Actions CI/CD
- Docker Compose for local development
- Makefile with common commands

---

## 9. Missing Features for Data Platform

### HIGH Priority

1. **Data Lineage** - Track where data comes from and flows to
2. **Schema Evolution** - Handle schema changes gracefully
3. **Data Quality Rules** - Validation rules for bronze/silver/gold tiers
4. **Job Scheduling** - Scheduled ingestion and transformations
5. **User Access Control** - Per-table permissions

### MEDIUM Priority

6. **Data Preview Limits** - Protect against large table scans
7. **Export Functionality** - Download query results as CSV/Parquet
8. **Notifications** - Alerts on job completion/failure
9. **Usage Analytics** - Track popular tables, queries
10. **Table Comments/Documentation** - User-editable metadata

### LOW Priority

11. **Table Comparison** - Diff two tables
12. **Data Profiling** - Automatic statistics generation
13. **Collaboration** - Share queries, transformations
14. **Version Control for Wrangling** - Save/load transformation pipelines

---

## 10. Prioritized Action Items

### Immediate (This Sprint)

1. **[SECURITY]** Remove hardcoded credentials from `/config/settings.py`
2. **[SECURITY]** Add URL validation for API ingestion endpoint
3. **[PERF]** Fix SQL query to only load referenced tables
4. **[ARCH]** Use FastAPI dependency injection for catalog

### Short-term (1-2 Sprints)

5. **[TEST]** Add unit tests for core modules (80% target)
6. **[SECURITY]** Implement API key authentication
7. **[FRONTEND]** Add error boundaries and loading skeletons
8. **[ARCH]** Standardize API response format

### Medium-term (1-2 Months)

9. **[SCALE]** Add Redis caching layer
10. **[FRONTEND]** Integrate TanStack Query for data fetching
11. **[FEATURE]** Implement data quality rules
12. **[DX]** Add CI/CD pipeline with testing

### Long-term (3-6 Months)

13. **[SCALE]** Migrate to PostgreSQL catalog
14. **[FEATURE]** Data lineage tracking
15. **[SECURITY]** Full RBAC implementation
16. **[SCALE]** Kubernetes deployment configuration

---

## Summary

The Catalyst Data Platform has a solid foundation with good technology choices and reasonable code organization. The primary areas requiring immediate attention are:

1. **Security** - Hardcoded credentials and missing authentication
2. **Performance** - SQL query loading all tables
3. **Testing** - Near-zero test coverage
4. **Scalability** - Memory-bound session management

Addressing these issues will transform Catalyst from a capable prototype into a production-ready data platform.
