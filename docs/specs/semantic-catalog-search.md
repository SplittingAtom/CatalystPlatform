# Semantic Catalog Search with LanceDB

**Status**: Draft
**Date**: 2026-02-16
**Author**: Claude Code

---

## Problem

Catalyst users discover tables, views, gists, and functions through basic substring matching (`ILIKE '%term%'`). This approach has three fundamental limitations:

1. **No semantic understanding** - Searching "revenue" won't find a table named `quarterly_earnings` or a view called `sales_summary` even though they're conceptually related.
2. **No relevance ranking** - Results are unordered. A table whose description is "Revenue by quarter" ranks the same as one where "revenue" appears buried in a column name.
3. **No cross-entity discovery** - There is no unified way to search across tables, views, gists, and functions simultaneously.

## Solution

Add a LanceDB-powered semantic search layer that embeds catalog metadata into vectors and exposes a unified search API. LanceDB runs embedded (like DuckDB), stores Lance files on the local filesystem, and shares Catalyst's existing Arrow/DataFusion foundations.

## Architecture

```
                    ┌──────────────────────────────┐
                    │        Unified Search UI      │
                    │   ⌘K / Ctrl+K command palette │
                    └──────────────┬───────────────┘
                                   │ REST
                                   ▼
                    ┌──────────────────────────────┐
                    │   GET /search?q=...           │
                    │   api/routes/search.py        │
                    └──────────────┬───────────────┘
                                   │
                    ┌──────────────▼───────────────┐
                    │   SemanticSearchService       │
                    │   core/semantic_search.py     │
                    │                               │
                    │  ┌─────────┐  ┌────────────┐ │
                    │  │ LanceDB │  │ PostgreSQL  │ │
                    │  │ (vector │  │ (filters,   │ │
                    │  │  search)│  │  ACL, tags) │ │
                    │  └─────────┘  └────────────┘ │
                    └──────────────────────────────┘
                                   │
                    ┌──────────────▼───────────────┐
                    │   Embedding Model             │
                    │   all-MiniLM-L6-v2 (384-dim) │
                    │   runs locally via sentence-  │
                    │   transformers                │
                    └──────────────────────────────┘
```

LanceDB runs **embedded** inside the Python API process. No new service, port, or container required.

## What Gets Indexed

### Entity: Table

Each Iceberg table produces one document with concatenated metadata:

```
Table: batting
Namespace: mlb (Gold tier)
Catalog: baseball
Description: Season batting statistics for Major League Baseball players
Columns: player_id (string), year (long), team (string), games (long),
         at_bats (long), hits (long), home_runs (long), batting_avg (double)
Partitioned by: year
```

**Source**: `core/catalog.py` → `get_table_schema()`, `get_namespace_properties()`

### Entity: View

```
View: top_hitters
Namespace: mlb
Catalog: baseball
Description: Players with batting average above .300 in the last 5 seasons
SQL: SELECT player_id, year, batting_avg FROM baseball.mlb.batting
     WHERE batting_avg > 0.300 AND year >= 2021
Tags: analytics, performance
```

**Source**: `core/views_repository.py` → `get_view()`

### Entity: Gist

```
Gist: Revenue by Region Rollup
Language: sql
Description: Quarterly revenue aggregation with YoY comparison
Tags: finance, quarterly, revenue
Code: WITH quarterly AS (
  SELECT region, quarter, SUM(amount) as revenue ...
)
```

**Source**: `core/gists_repository.py` → `get_gist()`

### Entity: Function

```
Function: normalize_email
Description: Strips whitespace, lowercases, and validates email format
Code: def normalize_email(df, column="email"):
    return df.with_columns(pl.col(column).str.strip().str.to_lowercase())
```

**Source**: `core/functions_repository.py` → `get_function()`

## Data Model

### LanceDB Table Schema

A single LanceDB table named `catalog_search`:

| Column | Type | Description |
|--------|------|-------------|
| `id` | `string` | Unique key: `{entity_type}:{entity_id}` |
| `entity_type` | `string` | `table`, `view`, `gist`, `function` |
| `entity_id` | `string` | Table identifier or UUID |
| `catalog` | `string` | Catalog name (nullable for gists/functions) |
| `namespace` | `string` | Namespace name (nullable for gists/functions) |
| `name` | `string` | Display name |
| `description` | `string` | Human description |
| `content` | `string` | Full text used for embedding |
| `tier` | `string` | `bronze`, `silver`, `gold`, `sandbox` (tables only) |
| `owner_id` | `string` | Owner UUID (nullable for tables) |
| `tags` | `list[string]` | Associated tags |
| `popularity` | `float` | Normalized score (stars, views, executions) |
| `updated_at` | `timestamp` | Last modification time |
| `vector` | `vector[384]` | Embedding from all-MiniLM-L6-v2 |

### Storage Location

```
/home/ansible/projects/catalyst/data/lancedb/
└── catalog_search.lance/
```

This directory is gitignored. The index is ephemeral and rebuilt from source-of-truth databases on startup or on demand.

## API Design

### Unified Search

```
GET /search?q={query}&types={types}&catalog={catalog}&namespace={namespace}
            &tier={tier}&tags={tags}&limit={limit}&offset={offset}
```

**Parameters**:

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `q` | string | required | Natural language search query |
| `types` | string | `all` | Comma-separated: `tables,views,gists,functions` |
| `catalog` | string | - | Filter to specific catalog |
| `namespace` | string | - | Filter to specific namespace |
| `tier` | string | - | Filter by quality tier |
| `tags` | string | - | Comma-separated tag filter |
| `limit` | int | 20 | Max results (1-100) |
| `offset` | int | 0 | Pagination offset |

**Response**:

```json
{
  "query": "batting statistics",
  "total": 12,
  "results": [
    {
      "entity_type": "table",
      "entity_id": "baseball.mlb.batting",
      "name": "batting",
      "catalog": "baseball",
      "namespace": "mlb",
      "description": "Season batting statistics for MLB players",
      "tier": "gold",
      "score": 0.92,
      "matched_on": ["name", "description", "columns"],
      "preview": "Columns: player_id, year, team, games, at_bats, hits, home_runs, batting_avg",
      "tags": [],
      "updated_at": "2026-01-15T10:30:00Z"
    },
    {
      "entity_type": "view",
      "entity_id": "a1b2c3d4-...",
      "name": "top_hitters",
      "catalog": "baseball",
      "namespace": "mlb",
      "description": "Players with batting average above .300",
      "score": 0.87,
      "matched_on": ["description", "sql"],
      "preview": "SELECT player_id, year, batting_avg FROM baseball.mlb.batting ...",
      "tags": ["analytics", "performance"],
      "updated_at": "2026-02-01T14:00:00Z"
    },
    {
      "entity_type": "gist",
      "entity_id": "e5f6g7h8-...",
      "name": "Batting Average Trend Query",
      "description": "Compare batting averages across decades",
      "score": 0.81,
      "matched_on": ["title", "content"],
      "preview": "WITH decades AS (\n  SELECT player_id, ...",
      "tags": ["baseball", "trends"],
      "updated_at": "2026-01-20T09:00:00Z"
    }
  ]
}
```

### Suggestions (Autocomplete)

```
GET /search/suggest?prefix={prefix}&limit=5
```

Returns lightweight suggestions as the user types, powered by LanceDB full-text search (not vector) for speed:

```json
{
  "suggestions": [
    { "text": "batting", "entity_type": "table", "entity_id": "baseball.mlb.batting" },
    { "text": "batting_avg column", "entity_type": "table", "entity_id": "baseball.mlb.batting" },
    { "text": "Batting Average Trend Query", "entity_type": "gist", "entity_id": "e5f6..." }
  ]
}
```

### Reindex

```
POST /search/reindex
POST /search/reindex/{entity_type}
POST /search/reindex/{entity_type}/{entity_id}
```

Admin-only endpoints to trigger full or partial reindexing.

## Search Strategy: Hybrid

Every search query runs two passes and merges results:

1. **Vector search** (semantic) - Embed the query with the same model, find nearest neighbors. Catches conceptual matches like "revenue" → "quarterly_earnings".

2. **Full-text search** (keyword) - LanceDB BM25 index on the `content` and `name` fields. Catches exact keyword matches that may score low on vector similarity.

Final score = `(0.6 * vector_score) + (0.4 * fts_score)`, re-ranked by a small popularity boost:

```python
final_score = hybrid_score * (1 + 0.1 * popularity)
```

Post-search filtering is applied for `catalog`, `namespace`, `tier`, `tags`, and GBAC visibility rules (via PostgreSQL join when auth is enabled).

## Embedding Model

**Model**: `sentence-transformers/all-MiniLM-L6-v2`

| Property | Value |
|----------|-------|
| Dimensions | 384 |
| Model size | 80 MB |
| Speed | ~14,000 sentences/sec on CPU |
| Quality | Strong for English short-text similarity |

**Why this model**:
- Small enough to run on CPU without GPU
- Fast enough for real-time query embedding (~5ms per query)
- Good quality for metadata-length text (table names, descriptions, short SQL)
- Well-supported by `sentence-transformers` library (already compatible with PyArrow ecosystem)

**Loading**: Lazy-loaded on first search request. Cached in process memory.

```python
from sentence_transformers import SentenceTransformer

_model = None

def get_embedding_model():
    global _model
    if _model is None:
        _model = SentenceTransformer("all-MiniLM-L6-v2")
    return _model
```

## Indexing

### When Documents Are Indexed

| Event | Action |
|-------|--------|
| API startup | Background full reindex if index is empty or stale |
| Table created/altered/dropped | Upsert/delete single document |
| View created/updated/deleted | Upsert/delete single document |
| Gist created/updated/deleted | Upsert/delete single document |
| Function created/updated/deleted | Upsert/delete single document |
| `POST /search/reindex` | Full rebuild from source databases |

### Incremental Indexing

Mutations in existing repositories call the search service asynchronously:

```python
# In views_repository.py after create_view():
async def create_view(self, view: CreateViewRequest, user_id: UUID) -> View:
    view = await self._insert_view(view, user_id)
    # Fire-and-forget indexing (don't block the response)
    asyncio.create_task(self.search_service.index_view(view))
    return view
```

### Full Reindex

Runs on startup (background) and on-demand via admin API:

```python
async def full_reindex(self):
    documents = []

    # 1. Tables from Iceberg catalog
    for catalog_name in self.catalog.list_catalogs():
        for ns in self.catalog.list_namespaces(catalog_name):
            for table in self.catalog.list_tables(ns):
                doc = self._table_to_document(catalog_name, ns, table)
                documents.append(doc)

    # 2. Views from Iceberg catalog DB
    views = await self.views_repo.list_all_views()
    documents.extend(self._view_to_document(v) for v in views)

    # 3. Gists from App DB
    gists = await self.gists_repo.list_all_gists()
    documents.extend(self._gist_to_document(g) for g in gists)

    # 4. Functions from App DB
    functions = await self.functions_repo.list_all_functions()
    documents.extend(self._function_to_document(f) for f in functions)

    # 5. Batch embed and write to LanceDB
    embeddings = self.model.encode([d.content for d in documents])
    self.lance_table.add(documents_with_embeddings)
```

Expected reindex time for a typical installation (~1,000 entities): **< 5 seconds** on CPU.

## Backend Implementation

### New Files

```
core/
└── semantic_search.py       # SemanticSearchService class

api/routes/
└── search.py                # /search endpoints

models/
└── search.py                # Request/response models
```

### `core/semantic_search.py`

```python
import lancedb
from sentence_transformers import SentenceTransformer

class SemanticSearchService:
    def __init__(self, db_path: str = "data/lancedb"):
        self.db = lancedb.connect(db_path)
        self._model = None
        self._table = None

    @property
    def model(self) -> SentenceTransformer:
        if self._model is None:
            self._model = SentenceTransformer("all-MiniLM-L6-v2")
        return self._model

    @property
    def table(self) -> lancedb.table.Table:
        if self._table is None:
            self._table = self._get_or_create_table()
        return self._table

    async def search(
        self,
        query: str,
        types: list[str] | None = None,
        catalog: str | None = None,
        namespace: str | None = None,
        tier: str | None = None,
        tags: list[str] | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> SearchResults:
        query_embedding = self.model.encode(query)

        # Vector search
        vector_results = (
            self.table.search(query_embedding)
            .limit(limit + offset)
            .to_pandas()
        )

        # Full-text search
        fts_results = (
            self.table.search(query, query_type="fts")
            .limit(limit + offset)
            .to_pandas()
        )

        # Merge and re-rank
        merged = self._merge_results(vector_results, fts_results)

        # Apply filters
        if types:
            merged = merged[merged.entity_type.isin(types)]
        if catalog:
            merged = merged[merged.catalog == catalog]
        if namespace:
            merged = merged[merged.namespace == namespace]
        if tier:
            merged = merged[merged.tier == tier]

        return self._to_search_results(merged, offset, limit)

    async def index_entity(self, doc: SearchDocument):
        doc.vector = self.model.encode(doc.content)
        self.table.merge_insert("id").when_matched_update_all() \
            .when_not_matched_insert_all().execute([doc.to_dict()])

    async def delete_entity(self, entity_type: str, entity_id: str):
        self.table.delete(f"id = '{entity_type}:{entity_id}'")
```

### `models/search.py`

```python
from pydantic import BaseModel

class SearchResult(BaseModel):
    entity_type: str          # table, view, gist, function
    entity_id: str
    name: str
    catalog: str | None
    namespace: str | None
    description: str | None
    tier: str | None
    score: float
    matched_on: list[str]
    preview: str | None
    tags: list[str]
    updated_at: str | None

class SearchResults(BaseModel):
    query: str
    total: int
    results: list[SearchResult]

class SuggestionResult(BaseModel):
    text: str
    entity_type: str
    entity_id: str
```

### `api/routes/search.py`

```python
from fastapi import APIRouter, Query, Depends

router = APIRouter(prefix="/search", tags=["search"])

@router.get("", response_model=SearchResults)
async def unified_search(
    q: str = Query(..., min_length=1, max_length=500),
    types: str | None = Query(None),
    catalog: str | None = Query(None),
    namespace: str | None = Query(None),
    tier: str | None = Query(None),
    tags: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    search_service: SemanticSearchService = Depends(get_search_service),
):
    type_list = types.split(",") if types else None
    tag_list = tags.split(",") if tags else None
    return await search_service.search(
        query=q,
        types=type_list,
        catalog=catalog,
        namespace=namespace,
        tier=tier,
        tags=tag_list,
        limit=limit,
        offset=offset,
    )

@router.get("/suggest")
async def suggest(
    prefix: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(5, ge=1, le=20),
    search_service: SemanticSearchService = Depends(get_search_service),
):
    return await search_service.suggest(prefix, limit)

@router.post("/reindex")
async def reindex(
    background_tasks: BackgroundTasks,
    search_service: SemanticSearchService = Depends(get_search_service),
):
    background_tasks.add_task(search_service.full_reindex)
    return {"status": "reindex_started"}
```

### Wiring Into Existing Repositories

Each repository gets a thin integration hook. Example for views:

```python
# core/views_repository.py - existing method, add one line

async def create_view(self, data: CreateViewRequest, user_id: UUID) -> View:
    view = await self._insert_view(data, user_id)
    asyncio.create_task(self.search_service.index_view(view))  # <-- new
    return view

async def update_view(self, view_id: UUID, data: UpdateViewRequest, user_id: UUID) -> View:
    view = await self._update_view(view_id, data, user_id)
    asyncio.create_task(self.search_service.index_view(view))  # <-- new
    return view

async def delete_view(self, view_id: UUID, user_id: UUID) -> None:
    await self._delete_view(view_id, user_id)
    asyncio.create_task(self.search_service.delete_entity("view", str(view_id)))  # <-- new
```

Same pattern for `gists_repository.py`, `functions_repository.py`, and `catalog.py` table operations.

## UI Design

### Command Palette (Primary Entry Point)

A `Ctrl+K` / `Cmd+K` command palette overlay, consistent with modern dev tools:

```
┌─────────────────────────────────────────────────────────────────┐
│  🔍  batting statistics                                    ⌘K  │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ── Tables ──────────────────────────────────────────────────── │
│  📊 baseball.mlb.batting                           Gold   0.92 │
│     Season batting statistics for MLB players                   │
│                                                                 │
│  📊 baseball.mlb_raw.batting                     Bronze   0.78 │
│     Raw batting data before validation                          │
│                                                                 │
│  ── Views ───────────────────────────────────────────────────── │
│  👁 baseball.mlb.top_hitters                               0.87 │
│     Players with batting average above .300                     │
│                                                                 │
│  ── Gists ───────────────────────────────────────────────────── │
│  📝 Batting Average Trend Query                            0.81 │
│     Compare batting averages across decades                     │
│                                                                 │
│  ── Functions ───────────────────────────────────────────────── │
│  ⚡ calculate_war                                          0.64 │
│     Compute Wins Above Replacement for batters                  │
│                                                                 │
├─────────────────────────────────────────────────────────────────┤
│  Filter: [All ▾] [Catalog ▾] [Tier ▾]    12 results            │
└─────────────────────────────────────────────────────────────────┘
```

**Behavior**:
- Opens with `Ctrl+K` / `Cmd+K` from anywhere in the app
- Debounced search (300ms) after 2+ characters
- Arrow keys to navigate, Enter to select
- Selecting a table opens it in the Query tab
- Selecting a view opens it in the Views panel
- Selecting a gist opens it in the Gists editor
- Escape to close

### Component Structure

```
ui/src/components/search/
├── command-palette.tsx          # Overlay dialog (⌘K trigger)
├── search-input.tsx             # Input with debounce and suggestions
├── search-results.tsx           # Grouped result list
├── search-result-item.tsx       # Single result row
├── search-filters.tsx           # Type, catalog, tier filter chips
└── use-search.ts                # Hook: calls /search API, manages state
```

### Integration Points

| Location | Change |
|----------|--------|
| `ui/src/app/layout.tsx` | Register `Ctrl+K` global shortcut, mount `<CommandPalette />` |
| `ui/src/components/catalog/catalog-tab.tsx` | Replace client-side filter with link to command palette |
| `ui/src/components/query/table-tree/table-tree.tsx` | Add search icon that opens command palette |
| `ui/src/components/gists/gist-list.tsx` | Option to use semantic search instead of ILIKE |

### API Client

```typescript
// ui/src/lib/search-api.ts

export interface SearchResult {
  entity_type: "table" | "view" | "gist" | "function"
  entity_id: string
  name: string
  catalog: string | null
  namespace: string | null
  description: string | null
  tier: string | null
  score: number
  matched_on: string[]
  preview: string | null
  tags: string[]
  updated_at: string | null
}

export interface SearchResponse {
  query: string
  total: number
  results: SearchResult[]
}

export async function searchCatalog(
  query: string,
  options?: {
    types?: string[]
    catalog?: string
    namespace?: string
    tier?: string
    tags?: string[]
    limit?: number
    offset?: number
  }
): Promise<SearchResponse> {
  const params = new URLSearchParams({ q: query })
  if (options?.types) params.set("types", options.types.join(","))
  if (options?.catalog) params.set("catalog", options.catalog)
  if (options?.namespace) params.set("namespace", options.namespace)
  if (options?.tier) params.set("tier", options.tier)
  if (options?.tags) params.set("tags", options.tags.join(","))
  if (options?.limit) params.set("limit", String(options.limit))
  if (options?.offset) params.set("offset", String(options.offset))

  const res = await fetch(`/api/search?${params}`)
  return res.json()
}
```

## Dependencies

### Python (new)

```
lancedb>=0.15
sentence-transformers>=3.0
```

`sentence-transformers` pulls in `torch` (CPU-only is sufficient). Total added footprint: ~500 MB for torch CPU + model weights. This is a one-time cost; the model is cached after first download.

**Alternative for lighter footprint**: Use `onnxruntime` + exported ONNX model (~20 MB) instead of full PyTorch. This trades setup simplicity for a much smaller dependency.

### UI (no new deps)

Uses existing `fetch`, shadcn `Dialog`, and `cmdk` (if not already present) for the command palette. The shadcn `CommandDialog` component is the natural fit.

## GBAC Integration

When `auth_enabled` is true, search results must respect visibility rules:

```python
async def search(self, query, ..., user_id: UUID | None = None):
    results = self._raw_search(query, ...)

    if not auth_enabled():
        return results

    # Filter results the user cannot see
    visible_results = []
    for r in results:
        if r.entity_type == "table":
            # Tables are visible if user has namespace access
            visible_results.append(r)  # Tables don't have per-table ACL today
        elif r.entity_type == "view":
            view = await self.views_repo.get_view(r.entity_id, user_id)
            if view:  # get_view returns None if no access
                visible_results.append(r)
        elif r.entity_type == "gist":
            gist = await self.gists_repo.get_gist(r.entity_id, user_id)
            if gist:
                visible_results.append(r)
        elif r.entity_type == "function":
            func = await self.functions_repo.get_function(r.entity_id, user_id)
            if func:
                visible_results.append(r)

    return visible_results
```

Note: This is a post-filter approach. For large result sets, over-fetch from LanceDB (e.g., 3x limit) to ensure enough visible results after filtering.

## Phased Rollout

### Phase 1: Tables + Views (1-2 days)

- `core/semantic_search.py` with LanceDB setup and embedding
- `api/routes/search.py` with `GET /search` and `POST /search/reindex`
- `models/search.py` with response types
- Index tables from Iceberg catalog on startup
- Index views from views repository on startup
- Hook into `views_repository.py` for incremental updates
- Manual reindex endpoint for tables (Iceberg has no change hooks)

**Deliverable**: `GET /search?q=batting+statistics&types=tables,views` returns ranked results.

### Phase 2: Gists + Functions (0.5 day)

- Add gist and function document builders
- Hook into `gists_repository.py` and `functions_repository.py`
- Include in full reindex

**Deliverable**: Unified search across all four entity types.

### Phase 3: Command Palette UI (1 day)

- `CommandPalette` component using shadcn `CommandDialog`
- `useSearch` hook with debounced API calls
- Global `Ctrl+K` registration
- Result navigation (keyboard + click)
- Entity-specific actions (open table, view gist, etc.)

**Deliverable**: Users can press `Ctrl+K` and find anything in the platform by describing it.

### Phase 4: Suggestions + Polish (0.5 day)

- `GET /search/suggest` endpoint using LanceDB FTS
- Typeahead in the command palette
- Filter chips (type, catalog, tier)
- "No results" state with suggestions

## Performance Expectations

| Metric | Target | Notes |
|--------|--------|-------|
| Query latency (p50) | < 50ms | Embedding (~5ms) + LanceDB search (~10ms) + filtering |
| Query latency (p99) | < 200ms | Cold model load excluded |
| Full reindex (1,000 entities) | < 5s | Batch embedding is fast on CPU |
| Incremental index (1 entity) | < 50ms | Single embedding + upsert |
| Index size on disk | < 50 MB | 1,000 docs × 384-dim vectors |
| Memory (model loaded) | ~200 MB | all-MiniLM-L6-v2 in memory |
| First query (cold start) | ~3s | Model load from disk (cached after) |

## Testing Plan

### Unit Tests

- `tests/test_semantic_search.py`
  - Document builder produces correct text for each entity type
  - Hybrid score merging logic
  - Filter application (type, catalog, namespace, tier, tags)
  - GBAC post-filtering

### Integration Tests

- `tests/test_search_api.py`
  - `GET /search` returns ranked results
  - `GET /search?types=tables` filters correctly
  - `POST /search/reindex` triggers reindex
  - Empty query returns validation error
  - Auth-protected results are filtered when GBAC enabled

### E2E Tests

- Open command palette with `Ctrl+K`
- Type a query and see results appear
- Navigate with arrow keys and select a table
- Verify table opens in Query tab
- Search for a view by describing its logic (not its name)
- Verify the view appears in results

## Open Questions

1. **Model choice**: all-MiniLM-L6-v2 is good for English. If Catalyst is used with non-English metadata, consider `paraphrase-multilingual-MiniLM-L12-v2` (same speed, multilingual).

2. **Column-level search**: Should individual columns be searchable? ("find tables with a column called email") This would multiply document count but enable powerful discovery. Could be Phase 5.

3. **Search analytics**: Should we log search queries to understand what users are looking for? Useful for improving relevance but has privacy implications.

4. **ONNX vs PyTorch**: PyTorch is simpler to set up but adds ~500 MB. ONNX runtime is ~20 MB but requires exporting the model. For a Docker deployment, PyTorch is fine. For edge/lightweight, prefer ONNX.
