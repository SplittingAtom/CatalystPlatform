# Domain Modeling Implementation Plan

**Module**: Domain Modeling (Semantic Layer)
**Spec**: [domain-modeling-spec.md](./domain-modeling-spec.md)
**Status**: Planning
**Estimated Duration**: 6 weeks

---

## Overview

This plan implements the Domain Modeling module in 6 phases, following existing Catalyst patterns for repositories, API routes, and UI components.

### Key Dependencies

| Dependency | Purpose | Status |
|------------|---------|--------|
| React Flow (`@xyflow/react`) | Graph canvas for visual modeling | To install |
| Existing Views module | Generated views use Views infrastructure | Available |
| DuckDB query engine | SQL generation and validation | Available |
| Supabase App DB | Store domain definitions | Available |

### File Structure Overview

```
/home/ansible/projects/catalyst/
├── docker/supabase/init/
│   └── 13-domain-modeling-schema.sql       # NEW: Database schema
├── models/
│   └── domain_modeling.py                   # NEW: Pydantic models
├── core/
│   ├── domain_modeling_repository.py        # NEW: Data access layer
│   ├── metric_expression_parser.py          # NEW: Parse metric DSL
│   └── view_sql_generator.py                # NEW: Generate view SQL
├── api/routes/
│   └── domains.py                           # NEW: API endpoints
├── ui/src/
│   ├── types/
│   │   └── domain-modeling.ts               # NEW: TypeScript types
│   ├── lib/
│   │   └── domain-modeling-api.ts           # NEW: API client
│   ├── app/domains/
│   │   ├── page.tsx                         # NEW: Domain list
│   │   └── [id]/
│   │       └── page.tsx                     # NEW: Domain canvas
│   └── components/domains/
│       ├── domain-canvas.tsx                # NEW: React Flow canvas
│       ├── entity-node.tsx                  # NEW: Entity node component
│       ├── table-node.tsx                   # NEW: Table node component
│       ├── relationship-edge.tsx            # NEW: Relationship edge
│       ├── entity-panel.tsx                 # NEW: Entity detail panel
│       ├── metric-editor.tsx                # NEW: Metric editor dialog
│       ├── field-editor.tsx                 # NEW: Field editor dialog
│       ├── relationship-editor.tsx          # NEW: Relationship dialog
│       ├── publish-dialog.tsx               # NEW: Publish confirmation
│       └── tables-sidebar.tsx               # NEW: Draggable tables
```

---

## Phase 1: Foundation (Backend)

**Goal**: Database schema, models, repository, and basic Domain CRUD API.

### Step 1.1: Database Schema

**File**: `docker/supabase/init/13-domain-modeling-schema.sql`

```sql
-- Feature flag
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('domain_modeling_enabled', false, 'Enable Domain Modeling semantic layer module')
ON CONFLICT (flag_key) DO NOTHING;

-- Domains
CREATE TABLE IF NOT EXISTS public.domains (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(128) NOT NULL,
    namespace VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    catalog VARCHAR(128) NOT NULL,
    owner_id UUID NOT NULL REFERENCES public.users(id),
    visibility VARCHAR(20) DEFAULT 'private' CHECK (visibility IN ('private', 'group', 'public')),
    status VARCHAR(20) DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    version INTEGER DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(catalog, namespace)
);

-- Entities
CREATE TABLE IF NOT EXISTS public.domain_entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    icon VARCHAR(50),
    color VARCHAR(7),
    primary_table_id UUID,
    position_x FLOAT DEFAULT 0,
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, name)
);

-- Table Links
CREATE TABLE IF NOT EXISTS public.entity_table_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    table_identifier VARCHAR(512) NOT NULL,
    alias VARCHAR(64) NOT NULL,
    role VARCHAR(20) DEFAULT 'dimension' CHECK (role IN ('primary', 'dimension', 'fact', 'bridge')),
    primary_key JSONB NOT NULL DEFAULT '[]',
    position_x FLOAT DEFAULT 0,
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, alias)
);

-- Relationships
CREATE TABLE IF NOT EXISTS public.entity_table_relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    source_table_id UUID NOT NULL REFERENCES public.entity_table_links(id) ON DELETE CASCADE,
    target_table_id UUID NOT NULL REFERENCES public.entity_table_links(id) ON DELETE CASCADE,
    source_columns JSONB NOT NULL DEFAULT '[]',
    target_columns JSONB NOT NULL DEFAULT '[]',
    join_type VARCHAR(10) DEFAULT 'left' CHECK (join_type IN ('inner', 'left', 'right', 'full')),
    cardinality VARCHAR(20) DEFAULT 'many_to_one' CHECK (cardinality IN ('one_to_one', 'one_to_many', 'many_to_one', 'many_to_many')),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Fields
CREATE TABLE IF NOT EXISTS public.entity_fields (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    source_table_id UUID NOT NULL REFERENCES public.entity_table_links(id) ON DELETE CASCADE,
    source_column VARCHAR(128) NOT NULL,
    data_type VARCHAR(50) NOT NULL,
    is_dimension BOOLEAN DEFAULT false,
    is_visible BOOLEAN DEFAULT true,
    format VARCHAR(50),
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name)
);

-- Metrics
CREATE TABLE IF NOT EXISTS public.entity_metrics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    expression TEXT NOT NULL,
    data_type VARCHAR(50) DEFAULT 'double',
    format VARCHAR(50),
    aggregation VARCHAR(20) DEFAULT 'sum' CHECK (aggregation IN ('sum', 'avg', 'count', 'min', 'max', 'none')),
    is_additive BOOLEAN DEFAULT true,
    filters JSONB,
    depends_on UUID[] DEFAULT '{}',
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name)
);

-- Generated Views Tracking
CREATE TABLE IF NOT EXISTS public.domain_generated_views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    view_identifier VARCHAR(512) NOT NULL,
    generated_sql TEXT NOT NULL,
    schema JSONB NOT NULL,
    version INTEGER NOT NULL,
    generated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, version)
);

-- Version History
CREATE TABLE IF NOT EXISTS public.domain_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    snapshot JSONB NOT NULL,
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'publish', 'rollback')),
    change_reason TEXT,
    created_by UUID NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, version)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_domains_catalog ON public.domains(catalog);
CREATE INDEX IF NOT EXISTS idx_domains_owner ON public.domains(owner_id);
CREATE INDEX IF NOT EXISTS idx_domains_status ON public.domains(status);
CREATE INDEX IF NOT EXISTS idx_entities_domain ON public.domain_entities(domain_id);
CREATE INDEX IF NOT EXISTS idx_table_links_entity ON public.entity_table_links(entity_id);
CREATE INDEX IF NOT EXISTS idx_relationships_entity ON public.entity_table_relationships(entity_id);
CREATE INDEX IF NOT EXISTS idx_fields_entity ON public.entity_fields(entity_id);
CREATE INDEX IF NOT EXISTS idx_metrics_entity ON public.entity_metrics(entity_id);
CREATE INDEX IF NOT EXISTS idx_generated_views_domain ON public.domain_generated_views(domain_id);
```

**Acceptance Criteria**:
- [ ] Schema applies cleanly to fresh database
- [ ] All foreign key constraints work
- [ ] Unique constraints prevent duplicates
- [ ] Feature flag exists and defaults to false

---

### Step 1.2: Pydantic Models

**File**: `models/domain_modeling.py`

Create Pydantic models mirroring the database schema. Follow patterns from `models/views.py`.

**Models to create**:
- `DomainCreate`, `DomainUpdate`, `Domain`, `DomainList`
- `EntityCreate`, `EntityUpdate`, `Entity`
- `TableLinkCreate`, `TableLinkUpdate`, `TableLink`
- `RelationshipCreate`, `RelationshipUpdate`, `Relationship`
- `FieldCreate`, `FieldUpdate`, `Field`
- `MetricCreate`, `MetricUpdate`, `Metric`
- `GeneratedView`
- `DomainVersion`
- `DomainExport` (full domain with all nested objects)

**Key validations**:
- Name pattern: `^[a-z][a-z0-9_]*$`
- Namespace pattern: `^[a-z][a-z0-9_]*$`
- Color pattern: `^#[0-9a-fA-F]{6}$` (optional)
- Table identifier must match domain catalog

**Acceptance Criteria**:
- [ ] All models have proper type hints
- [ ] Validators enforce naming conventions
- [ ] Nested models work for export/import

---

### Step 1.3: Repository Layer

**File**: `core/domain_modeling_repository.py`

Follow patterns from `core/views_repository.py` and `core/base_repository.py`.

**Methods**:

```python
class DomainModelingRepository(BaseRepository):
    # Domains
    async def list_domains(filters, pagination) -> DomainList
    async def get_domain(domain_id) -> Domain
    async def create_domain(data, owner_id) -> Domain
    async def update_domain(domain_id, data) -> Domain
    async def delete_domain(domain_id) -> None

    # Entities
    async def list_entities(domain_id) -> list[Entity]
    async def get_entity(entity_id) -> Entity
    async def create_entity(domain_id, data) -> Entity
    async def update_entity(entity_id, data) -> Entity
    async def delete_entity(entity_id) -> None
    async def update_entity_position(entity_id, x, y) -> None

    # Table Links
    async def list_table_links(entity_id) -> list[TableLink]
    async def create_table_link(entity_id, data) -> TableLink
    async def update_table_link(link_id, data) -> TableLink
    async def delete_table_link(link_id) -> None

    # Relationships
    async def list_relationships(entity_id) -> list[Relationship]
    async def create_relationship(entity_id, data) -> Relationship
    async def update_relationship(rel_id, data) -> Relationship
    async def delete_relationship(rel_id) -> None
    async def suggest_relationships(entity_id) -> list[RelationshipSuggestion]

    # Fields
    async def list_fields(entity_id) -> list[Field]
    async def create_field(entity_id, data) -> Field
    async def update_field(field_id, data) -> Field
    async def delete_field(field_id) -> None
    async def import_all_fields(entity_id) -> list[Field]
    async def reorder_fields(entity_id, field_ids) -> None

    # Metrics
    async def list_metrics(entity_id) -> list[Metric]
    async def get_metric(metric_id) -> Metric
    async def create_metric(entity_id, data) -> Metric
    async def update_metric(metric_id, data) -> Metric
    async def delete_metric(metric_id) -> None
    async def validate_metric_expression(entity_id, expression) -> ValidationResult
    async def preview_metric(metric_id, limit) -> PreviewResult

    # Publishing
    async def get_domain_full(domain_id) -> DomainExport
    async def create_version_snapshot(domain_id, change_type, reason, user_id) -> DomainVersion
    async def list_versions(domain_id) -> list[DomainVersion]
    async def get_version(domain_id, version) -> DomainVersion

    # Generated Views
    async def save_generated_view(domain_id, entity_id, view_data) -> GeneratedView
    async def list_generated_views(domain_id) -> list[GeneratedView]
```

**Acceptance Criteria**:
- [ ] All CRUD operations work
- [ ] Proper error handling (not found, duplicates)
- [ ] Cascade deletes work correctly
- [ ] Position updates are efficient (no full entity reload)

---

### Step 1.4: API Routes (Domain CRUD)

**File**: `api/routes/domains.py`

Follow patterns from `api/routes/views.py`.

**Endpoints (Phase 1)**:

```python
router = APIRouter(prefix="/api/domains", tags=["Domain Modeling"])

# Health check
@router.get("/health")
async def health_check()

# Domain CRUD
@router.get("")
async def list_domains(catalog, status, visibility, search, page, limit, sort_by, sort_order)

@router.post("", status_code=201)
async def create_domain(data: DomainCreate)

@router.get("/{domain_id}")
async def get_domain(domain_id: UUID)

@router.put("/{domain_id}")
async def update_domain(domain_id: UUID, data: DomainUpdate)

@router.delete("/{domain_id}")
async def delete_domain(domain_id: UUID)
```

**Register in `api/main.py`**:
```python
from api.routes import domains
app.include_router(domains.router)
```

**Acceptance Criteria**:
- [ ] Feature flag check on all endpoints
- [ ] Auth required (get current user)
- [ ] Owner-only for update/delete
- [ ] Proper HTTP status codes
- [ ] OpenAPI docs generated

---

### Step 1.5: Unit Tests (Phase 1)

**File**: `tests/unit/test_domain_modeling_repository.py`

Test all repository methods with mocked database.

**File**: `tests/integration/test_domains_api.py`

Test API endpoints with real database.

**Acceptance Criteria**:
- [ ] 80%+ coverage for repository
- [ ] All API endpoints have integration tests
- [ ] Error cases tested (404, 403, 409)

---

## Phase 2: Canvas UI Foundation

**Goal**: Domain list page, canvas with React Flow, basic entity creation.

### Step 2.1: Install Dependencies

```bash
cd ui && npm install @xyflow/react
```

**Acceptance Criteria**:
- [ ] React Flow installed
- [ ] No peer dependency conflicts

---

### Step 2.2: TypeScript Types

**File**: `ui/src/types/domain-modeling.ts`

```typescript
export interface Domain {
  id: string
  name: string
  namespace: string
  display_name: string
  description: string | null
  catalog: string
  owner_id: string
  owner_name?: string
  visibility: 'private' | 'group' | 'public'
  status: 'draft' | 'published' | 'archived'
  version: number
  entity_count?: number
  created_at: string
  updated_at: string
}

export interface Entity {
  id: string
  domain_id: string
  name: string
  display_name: string
  description: string | null
  icon: string | null
  color: string | null
  primary_table_id: string | null
  position_x: number
  position_y: number
  created_at: string
  updated_at: string
  // Nested data (optional, loaded separately)
  table_links?: TableLink[]
  fields?: Field[]
  metrics?: Metric[]
}

export interface TableLink {
  id: string
  entity_id: string
  table_identifier: string
  alias: string
  role: 'primary' | 'dimension' | 'fact' | 'bridge'
  primary_key: string[]
  position_x: number
  position_y: number
  created_at: string
  // Populated from catalog API
  schema?: TableSchema[]
}

export interface Relationship {
  id: string
  entity_id: string
  source_table_id: string
  target_table_id: string
  source_columns: string[]
  target_columns: string[]
  join_type: 'inner' | 'left' | 'right' | 'full'
  cardinality: 'one_to_one' | 'one_to_many' | 'many_to_one' | 'many_to_many'
  created_at: string
}

export interface Field {
  id: string
  entity_id: string
  name: string
  display_name: string
  description: string | null
  source_table_id: string
  source_column: string
  data_type: string
  is_dimension: boolean
  is_visible: boolean
  format: string | null
  sort_order: number
  created_at: string
}

export interface Metric {
  id: string
  entity_id: string
  name: string
  display_name: string
  description: string | null
  expression: string
  data_type: string
  format: string | null
  aggregation: 'sum' | 'avg' | 'count' | 'min' | 'max' | 'none'
  is_additive: boolean
  filters: Record<string, unknown> | null
  depends_on: string[]
  sort_order: number
  created_at: string
  updated_at: string
}

// React Flow node types
export interface EntityNodeData {
  entity: Entity
  isSelected: boolean
  onSelect: (id: string) => void
}

export interface TableNodeData {
  tableLink: TableLink
  entityId: string
}

// Canvas state
export interface CanvasState {
  zoom: number
  position: { x: number; y: number }
  selectedEntityId: string | null
  selectedTableLinkId: string | null
}
```

**Acceptance Criteria**:
- [ ] All types match API response shapes
- [ ] React Flow node data types defined

---

### Step 2.3: API Client

**File**: `ui/src/lib/domain-modeling-api.ts`

Follow patterns from `ui/src/lib/views-api.ts`.

```typescript
const API_BASE = '/api/domains'

// Domain operations
export async function listDomains(params): Promise<DomainListResponse>
export async function getDomain(id: string): Promise<Domain>
export async function createDomain(data: DomainCreate): Promise<Domain>
export async function updateDomain(id: string, data: DomainUpdate): Promise<Domain>
export async function deleteDomain(id: string): Promise<void>

// Entity operations
export async function listEntities(domainId: string): Promise<Entity[]>
export async function createEntity(domainId: string, data: EntityCreate): Promise<Entity>
export async function updateEntity(domainId: string, entityId: string, data): Promise<Entity>
export async function updateEntityPosition(domainId: string, entityId: string, x: number, y: number): Promise<void>
export async function deleteEntity(domainId: string, entityId: string): Promise<void>

// Table link operations
export async function listTableLinks(domainId: string, entityId: string): Promise<TableLink[]>
export async function createTableLink(domainId: string, entityId: string, data): Promise<TableLink>
export async function deleteTableLink(domainId: string, entityId: string, linkId: string): Promise<void>

// Relationship operations
export async function listRelationships(domainId: string, entityId: string): Promise<Relationship[]>
export async function createRelationship(domainId: string, entityId: string, data): Promise<Relationship>
export async function updateRelationship(domainId: string, entityId: string, relId: string, data): Promise<Relationship>
export async function deleteRelationship(domainId: string, entityId: string, relId: string): Promise<void>
export async function suggestRelationships(domainId: string, entityId: string): Promise<RelationshipSuggestion[]>

// Field operations
export async function listFields(domainId: string, entityId: string): Promise<Field[]>
export async function createField(domainId: string, entityId: string, data): Promise<Field>
export async function updateField(domainId: string, entityId: string, fieldId: string, data): Promise<Field>
export async function deleteField(domainId: string, entityId: string, fieldId: string): Promise<void>
export async function importAllFields(domainId: string, entityId: string): Promise<Field[]>

// Metric operations
export async function listMetrics(domainId: string, entityId: string): Promise<Metric[]>
export async function createMetric(domainId: string, entityId: string, data): Promise<Metric>
export async function updateMetric(domainId: string, entityId: string, metricId: string, data): Promise<Metric>
export async function deleteMetric(domainId: string, entityId: string, metricId: string): Promise<void>
export async function validateMetricExpression(domainId: string, entityId: string, expression: string): Promise<ValidationResult>
export async function previewMetric(domainId: string, entityId: string, metricId: string): Promise<PreviewResult>

// Publishing
export async function previewEntitySql(domainId: string, entityId: string): Promise<{ sql: string }>
export async function publishDomain(domainId: string, reason?: string): Promise<PublishResult>
export async function listVersions(domainId: string): Promise<DomainVersion[]>
export async function rollbackDomain(domainId: string, version: number): Promise<Domain>

// Export/Import
export async function exportDomain(domainId: string): Promise<DomainExport>
export async function importDomain(data: DomainExport): Promise<Domain>

// Available tables (for sidebar)
export async function getAvailableTables(catalog: string): Promise<TableInfo[]>
```

**Acceptance Criteria**:
- [ ] All endpoints have corresponding functions
- [ ] Proper error handling with typed errors
- [ ] Auth token passed automatically

---

### Step 2.4: Domain List Page

**File**: `ui/src/app/domains/page.tsx`

Follow patterns from `ui/src/app/views/page.tsx`.

**Features**:
- Header with "Create Domain" button
- Filter bar: catalog dropdown, status tabs, search
- Grid of domain cards showing:
  - Display name, description
  - Catalog badge
  - Entity count
  - Status badge (Draft/Published)
  - Owner avatar
  - Last updated
- Click card → navigate to `/domains/[id]`

**Components**:
- `ui/src/components/domains/domain-card.tsx`
- `ui/src/components/domains/create-domain-dialog.tsx`
- `ui/src/components/domains/domain-filters.tsx`

**Acceptance Criteria**:
- [ ] Lists domains with pagination
- [ ] Filters work (catalog, status, search)
- [ ] Create domain dialog works
- [ ] Empty state shown when no domains

---

### Step 2.5: Domain Canvas Page

**File**: `ui/src/app/domains/[id]/page.tsx`

**Layout**:
```
┌─────────────────────────────────────────────────────────────┐
│ ← Back    Domain Name                    [Preview] [Publish]│
├────────────┬────────────────────────────────────────────────┤
│            │                                                │
│  Tables    │           React Flow Canvas                    │
│  Sidebar   │                                                │
│            │                                                │
│  ───────   │      [Entity Nodes]                            │
│  + Entity  │      [Table Nodes]                             │
│            │      [Relationship Edges]                      │
│            │                                                │
├────────────┴───────────────────────────────┬────────────────┤
│                                            │ Properties     │
│                                            │ Panel          │
│                                            │ (when entity   │
│                                            │  selected)     │
└────────────────────────────────────────────┴────────────────┘
```

**Components**:
- `ui/src/components/domains/domain-canvas.tsx` - React Flow wrapper
- `ui/src/components/domains/tables-sidebar.tsx` - Draggable table list
- `ui/src/components/domains/entity-node.tsx` - Entity node component
- `ui/src/components/domains/entity-panel.tsx` - Properties panel

**Acceptance Criteria**:
- [ ] Canvas renders with zoom/pan
- [ ] Tables sidebar shows catalog tables
- [ ] Can create entity via "+ Entity" button
- [ ] Entities render as nodes on canvas
- [ ] Can drag entities to reposition
- [ ] Position persists to database

---

### Step 2.6: Entity Node Component

**File**: `ui/src/components/domains/entity-node.tsx`

Custom React Flow node showing:
- Entity icon (configurable)
- Display name
- Field count badge
- Metric count badge
- Selection state (border highlight)
- Drag handle

**Acceptance Criteria**:
- [ ] Node renders entity data
- [ ] Click selects entity (opens panel)
- [ ] Double-click opens full editor
- [ ] Drag repositions node
- [ ] Connection handles visible on hover

---

## Phase 3: Table Linking & Relationships

**Goal**: Drag tables onto canvas, link to entities, define relationships.

### Step 3.1: Entity API Routes

**File**: `api/routes/domains.py` (extend)

```python
# Entities
@router.get("/{domain_id}/entities")
@router.post("/{domain_id}/entities", status_code=201)
@router.get("/{domain_id}/entities/{entity_id}")
@router.put("/{domain_id}/entities/{entity_id}")
@router.delete("/{domain_id}/entities/{entity_id}")
@router.patch("/{domain_id}/entities/{entity_id}/position")

# Table Links
@router.get("/{domain_id}/entities/{entity_id}/tables")
@router.post("/{domain_id}/entities/{entity_id}/tables", status_code=201)
@router.put("/{domain_id}/entities/{entity_id}/tables/{link_id}")
@router.delete("/{domain_id}/entities/{entity_id}/tables/{link_id}")

# Available tables for linking
@router.get("/available-tables")
async def get_available_tables(catalog: str)

# Relationships
@router.get("/{domain_id}/entities/{entity_id}/relationships")
@router.post("/{domain_id}/entities/{entity_id}/relationships", status_code=201)
@router.put("/{domain_id}/entities/{entity_id}/relationships/{rel_id}")
@router.delete("/{domain_id}/entities/{entity_id}/relationships/{rel_id}")
@router.get("/{domain_id}/entities/{entity_id}/relationships/suggest")
```

**Acceptance Criteria**:
- [ ] All CRUD operations work
- [ ] Table identifier validated against domain catalog
- [ ] Relationship suggestions based on column name matching

---

### Step 3.2: Table Node Component

**File**: `ui/src/components/domains/table-node.tsx`

Shows linked table on canvas:
- Table icon
- Table name (alias)
- Role badge (primary/dimension/fact)
- Column count
- Connection handles (for relationships)

**Acceptance Criteria**:
- [ ] Renders table link data
- [ ] Shows as child of entity visually
- [ ] Has source/target connection handles

---

### Step 3.3: Drag & Drop Table Linking

**Implementation**:
1. Tables sidebar shows available tables from catalog
2. User drags table from sidebar onto canvas
3. If dropped on entity node → create table link
4. If dropped on canvas → prompt to select entity or create new

**Components**:
- Extend `tables-sidebar.tsx` with drag source
- Add drop zone to `entity-node.tsx`
- `link-table-dialog.tsx` - Configure alias, role, primary key

**Acceptance Criteria**:
- [ ] Can drag table from sidebar
- [ ] Drop on entity creates link
- [ ] Dialog prompts for alias and primary key
- [ ] Table appears as node connected to entity

---

### Step 3.4: Relationship Edge Component

**File**: `ui/src/components/domains/relationship-edge.tsx`

Custom React Flow edge showing:
- Line between table nodes
- Join type label (LEFT, INNER, etc.)
- Cardinality indicator (1:N, N:1)
- Click to edit

**Acceptance Criteria**:
- [ ] Edge renders between linked tables
- [ ] Shows join type and cardinality
- [ ] Click opens relationship editor

---

### Step 3.5: Relationship Editor Dialog

**File**: `ui/src/components/domains/relationship-editor.tsx`

Modal dialog for defining/editing relationships:
- Source table and column dropdowns
- Target table and column dropdowns
- Join type radio buttons
- Cardinality radio buttons
- Auto-detection hint

**Acceptance Criteria**:
- [ ] Can create new relationship
- [ ] Can edit existing relationship
- [ ] Column dropdowns populated from table schemas
- [ ] Shows auto-detected suggestion if available

---

### Step 3.6: Drawing Relationships

**Implementation**:
1. User drags from table node handle to another table node
2. On connect → open relationship editor
3. Save creates edge on canvas

**Acceptance Criteria**:
- [ ] Can draw connection between table nodes
- [ ] Connection opens relationship editor
- [ ] Relationship persists to database
- [ ] Edge renders with relationship data

---

## Phase 4: Fields & Metrics

**Goal**: Field management, metric expression parser, metric editor.

### Step 4.1: Field & Metric API Routes

**File**: `api/routes/domains.py` (extend)

```python
# Fields
@router.get("/{domain_id}/entities/{entity_id}/fields")
@router.post("/{domain_id}/entities/{entity_id}/fields", status_code=201)
@router.put("/{domain_id}/entities/{entity_id}/fields/{field_id}")
@router.delete("/{domain_id}/entities/{entity_id}/fields/{field_id}")
@router.post("/{domain_id}/entities/{entity_id}/fields/import-all")
@router.patch("/{domain_id}/entities/{entity_id}/fields/reorder")

# Metrics
@router.get("/{domain_id}/entities/{entity_id}/metrics")
@router.post("/{domain_id}/entities/{entity_id}/metrics", status_code=201)
@router.get("/{domain_id}/entities/{entity_id}/metrics/{metric_id}")
@router.put("/{domain_id}/entities/{entity_id}/metrics/{metric_id}")
@router.delete("/{domain_id}/entities/{entity_id}/metrics/{metric_id}")
@router.post("/{domain_id}/entities/{entity_id}/metrics/validate")
@router.post("/{domain_id}/entities/{entity_id}/metrics/{metric_id}/preview")
```

**Acceptance Criteria**:
- [ ] All CRUD operations work
- [ ] Import-all pulls columns from all linked tables
- [ ] Reorder updates sort_order for all fields
- [ ] Metric validation returns errors/warnings

---

### Step 4.2: Metric Expression Parser

**File**: `core/metric_expression_parser.py`

Parse the metric DSL and convert to SQL:

```python
class MetricExpressionParser:
    def __init__(self, entity: Entity, table_links: list[TableLink], metrics: list[Metric]):
        self.entity = entity
        self.table_links = {tl.alias: tl for tl in table_links}
        self.metrics = {m.name: m for m in metrics}

    def parse(self, expression: str) -> ParseResult:
        """Parse expression and return SQL + validation errors."""
        pass

    def resolve_metric_reference(self, metric_name: str) -> str:
        """Resolve ${metric_name} to its SQL expression."""
        pass

    def resolve_table_column(self, reference: str) -> str:
        """Resolve alias.column to full table reference."""
        pass

    def convert_filter_to_sql(self, filter_clause: str) -> str:
        """Convert WHERE clause to FILTER (WHERE ...)."""
        pass
```

**Supported syntax**:
- `SUM(alias.column)` → `SUM(alias.column)`
- `COUNT(alias.column)` → `COUNT(alias.column)`
- `${other_metric}` → inline the other metric's SQL
- `SUM(x) WHERE condition` → `SUM(x) FILTER (WHERE condition)`
- Math operators: `+`, `-`, `*`, `/`
- Functions: `ROUND()`, `NULLIF()`, `COALESCE()`

**Acceptance Criteria**:
- [ ] Parses simple aggregations
- [ ] Resolves metric references (detects cycles)
- [ ] Converts WHERE to FILTER
- [ ] Returns clear error messages

---

### Step 4.3: Entity Properties Panel

**File**: `ui/src/components/domains/entity-panel.tsx`

Right sidebar showing selected entity details:

**Sections**:
1. **General** - Name, display name, description (editable)
2. **Linked Tables** - List with role badges, add button
3. **Fields** - Checkboxes for visibility, dimension toggle, reorder
4. **Metrics** - List with format badges, add/edit buttons

**Acceptance Criteria**:
- [ ] Shows when entity selected
- [ ] General section editable inline
- [ ] Can add/remove table links
- [ ] Can toggle field visibility
- [ ] Can add/edit/delete metrics

---

### Step 4.4: Field Editor Dialog

**File**: `ui/src/components/domains/field-editor.tsx`

Dialog for adding/editing fields:
- Source table dropdown
- Source column dropdown (filtered by table)
- Name (auto-populated from column)
- Display name
- Description
- Is dimension checkbox
- Format dropdown

**Acceptance Criteria**:
- [ ] Can add field from any linked table
- [ ] Can edit existing field
- [ ] Name validated for uniqueness

---

### Step 4.5: Metric Editor Dialog

**File**: `ui/src/components/domains/metric-editor.tsx`

Full-featured metric editor:
- Name, display name, description
- Expression editor with syntax highlighting
- Available fields list (click to insert)
- Available metrics list (click to insert as `${name}`)
- Data type dropdown
- Format dropdown
- Aggregation dropdown
- Is additive checkbox
- Validate button (shows errors inline)
- Preview button (shows sample result)

**Acceptance Criteria**:
- [ ] Expression editor with basic highlighting
- [ ] Click field/metric inserts into expression
- [ ] Validate shows parse errors
- [ ] Preview shows sample calculation result

---

## Phase 5: View Generation & Publishing

**Goal**: Generate SQL from entities, preview, publish to Views module.

### Step 5.1: SQL Generation Engine

**File**: `core/view_sql_generator.py`

```python
class ViewSqlGenerator:
    def __init__(self, entity: Entity, table_links: list[TableLink],
                 relationships: list[Relationship], fields: list[Field],
                 metrics: list[Metric]):
        pass

    def generate(self) -> GeneratedSql:
        """Generate complete SELECT statement for entity view."""
        pass

    def build_from_clause(self) -> str:
        """Build FROM with JOINs based on relationships."""
        pass

    def build_select_fields(self) -> list[str]:
        """Build SELECT columns for visible fields."""
        pass

    def build_select_metrics(self) -> list[str]:
        """Build SELECT columns for metrics."""
        pass

    def build_group_by(self) -> str:
        """Build GROUP BY for dimension fields."""
        pass

    def get_schema(self) -> list[dict]:
        """Return schema definition for generated view."""
        pass
```

**Generated SQL structure**:
```sql
SELECT
    -- Fields
    {alias}.{column} AS {field_name},
    ...

    -- Metrics
    {metric_sql} AS {metric_name},
    ...

FROM {primary_table} AS {alias}
LEFT JOIN {table2} AS {alias2} ON {join_condition}
...

GROUP BY {dimension_fields}
```

**Acceptance Criteria**:
- [ ] Generates valid DuckDB SQL
- [ ] Handles multiple table joins
- [ ] Includes all visible fields
- [ ] Includes all metrics with resolved expressions
- [ ] GROUP BY includes all non-aggregated fields

---

### Step 5.2: Preview SQL Endpoint

**File**: `api/routes/domains.py` (extend)

```python
@router.get("/{domain_id}/entities/{entity_id}/preview-sql")
async def preview_entity_sql(domain_id: UUID, entity_id: UUID):
    """Generate and return SQL without creating view."""
    pass
```

**Acceptance Criteria**:
- [ ] Returns generated SQL
- [ ] Returns inferred schema
- [ ] Validates SQL executes (dry run with LIMIT 0)

---

### Step 5.3: Publish Domain Endpoint

**File**: `api/routes/domains.py` (extend)

```python
@router.post("/{domain_id}/publish")
async def publish_domain(domain_id: UUID, reason: str = None):
    """
    Publish domain:
    1. Create namespace if not exists
    2. For each entity, generate view SQL
    3. Create/update view using Views module
    4. Save generated view record
    5. Create version snapshot
    6. Update domain status to 'published'
    """
    pass
```

**Integration with Views module**:
- Use `views_repository.create_view()` or `update_view()`
- View owner = domain owner
- View visibility = domain visibility
- View tags = `["domain:{domain_name}", "entity:{entity_name}"]`

**Acceptance Criteria**:
- [ ] Creates namespace in catalog if needed
- [ ] Creates/updates views for all entities
- [ ] Saves generated SQL and schema
- [ ] Creates version snapshot
- [ ] Updates domain status

---

### Step 5.4: Version History & Rollback

**Endpoints**:
```python
@router.get("/{domain_id}/versions")
async def list_versions(domain_id: UUID)

@router.post("/{domain_id}/rollback/{version}")
async def rollback_domain(domain_id: UUID, version: int)
```

**Rollback behavior**:
1. Load version snapshot
2. Restore domain state from snapshot
3. Create new version with `change_type: rollback`
4. Re-publish if domain was published

**Acceptance Criteria**:
- [ ] Version history shows all changes
- [ ] Rollback restores full domain state
- [ ] Rollback creates new version (doesn't delete history)

---

### Step 5.5: Publish Dialog

**File**: `ui/src/components/domains/publish-dialog.tsx`

Confirmation dialog showing:
- List of entities to publish
- Field/metric counts per entity
- Warning if updating existing views
- Change reason input
- Preview SQL button per entity
- Publish button

**Acceptance Criteria**:
- [ ] Shows all entities that will be published
- [ ] Can preview SQL for each entity
- [ ] Shows warning for existing view updates
- [ ] Publishes with loading state
- [ ] Shows success/error result

---

### Step 5.6: SQL Preview Panel

**File**: `ui/src/components/domains/sql-preview-panel.tsx`

Slide-over or modal showing:
- Generated SQL with syntax highlighting
- Inferred schema table
- Copy SQL button
- Execute sample button (runs with LIMIT 10)

**Acceptance Criteria**:
- [ ] SQL highlighted with CodeMirror
- [ ] Schema table shows columns and types
- [ ] Can copy SQL to clipboard
- [ ] Can execute sample query

---

## Phase 6: Integration & Polish

**Goal**: Integrate with existing modules, add import/export, documentation.

### Step 6.1: Catalog Tree Integration

**File**: `ui/src/components/catalog/catalog-tab.tsx` (modify)

Show domain-generated views in catalog tree:
- Domain namespace appears under catalog
- Views shown with special icon (entity icon + eye)
- Tooltip shows "Generated from Domain: {domain_name}"

**Acceptance Criteria**:
- [ ] Domain namespace visible in tree
- [ ] Generated views distinguishable from regular views
- [ ] Click navigates to view details

---

### Step 6.2: Query Module Integration

Generated views work automatically since they're standard Iceberg views.

Additional enhancement:
- SQL autocomplete includes entity display names
- Tooltip shows metric descriptions

**Acceptance Criteria**:
- [ ] Can query generated views
- [ ] Autocomplete works for entity fields/metrics

---

### Step 6.3: BI/Insights Integration

**File**: `ui/src/components/bi/editor/data-source-selector.tsx` (modify)

Allow selecting entity as data source:
- Add "Domains" section to data source picker
- Selecting entity automatically uses its generated view
- Metrics shown as available measures

**Acceptance Criteria**:
- [ ] Can select domain entity as BI chart source
- [ ] Metrics appear as selectable measures
- [ ] Fields appear as selectable dimensions

---

### Step 6.4: Import/Export

**Endpoints**:
```python
@router.get("/{domain_id}/export")
async def export_domain(domain_id: UUID) -> DomainExport

@router.post("/import")
async def import_domain(data: DomainExport) -> Domain
```

**Export format**: JSON with full domain definition including all entities, links, relationships, fields, metrics.

**Import behavior**:
- Validates all referenced tables exist
- Creates domain with new ID
- Remaps all internal IDs

**UI Components**:
- Export button on domain card/page
- Import button on domain list page
- Import dialog with file upload and validation

**Acceptance Criteria**:
- [ ] Export produces valid JSON
- [ ] Import creates working domain
- [ ] Validation errors shown before import

---

### Step 6.5: Navigation & Sidebar

**File**: `ui/src/components/layout/sidebar.tsx` (modify)

Add Domain Modeling to sidebar:
```tsx
{
  name: 'Domain Modeling',
  href: '/domains',
  icon: NetworkIcon, // or similar graph icon
}
```

**Acceptance Criteria**:
- [ ] Domain Modeling appears in sidebar
- [ ] Active state when on /domains routes

---

### Step 6.6: Documentation

**Files**:
- Update `docs/domain-modeling-spec.md` with final implementation details
- Create `docs/domain-modeling-user-guide.md` with usage instructions
- Update `CLAUDE.md` with Domain Modeling overview
- Add API docs to `docs/api-reference.md`

**Acceptance Criteria**:
- [ ] Spec updated to match implementation
- [ ] User guide covers all features
- [ ] API reference complete

---

## Testing Strategy

### Unit Tests

| Area | File | Coverage Target |
|------|------|-----------------|
| Repository | `tests/unit/test_domain_modeling_repository.py` | 80% |
| Expression Parser | `tests/unit/test_metric_expression_parser.py` | 90% |
| SQL Generator | `tests/unit/test_view_sql_generator.py` | 90% |
| Pydantic Models | `tests/unit/test_domain_modeling_models.py` | 80% |

### Integration Tests

| Area | File |
|------|------|
| Domain API | `tests/integration/test_domains_api.py` |
| Entity API | `tests/integration/test_domain_entities_api.py` |
| Publishing | `tests/integration/test_domain_publishing.py` |

### E2E Tests

| Journey | File |
|---------|------|
| Create domain and entity | `tests/e2e/domain-modeling/create-domain.spec.ts` |
| Link tables and define relationships | `tests/e2e/domain-modeling/table-linking.spec.ts` |
| Create metrics | `tests/e2e/domain-modeling/metrics.spec.ts` |
| Publish and query | `tests/e2e/domain-modeling/publish.spec.ts` |

---

## Risk Assessment

| Risk | Impact | Mitigation |
|------|--------|------------|
| React Flow learning curve | Medium | Start with simple nodes, iterate |
| Metric expression complexity | High | Start with simple syntax, extend gradually |
| View generation edge cases | High | Comprehensive test suite, manual QA |
| Performance with large domains | Medium | Lazy load entity details, optimize queries |
| Cross-browser drag-and-drop | Low | React Flow handles this |

---

## Success Metrics

1. **Adoption**: 5+ domains created within first month
2. **Views generated**: 20+ entity views published
3. **Query usage**: Generated views used in 50+ queries
4. **BI integration**: 10+ charts using domain entities

---

## Appendix: File Reference

### Backend Files (New)

```
docker/supabase/init/13-domain-modeling-schema.sql
models/domain_modeling.py
core/domain_modeling_repository.py
core/metric_expression_parser.py
core/view_sql_generator.py
api/routes/domains.py
tests/unit/test_domain_modeling_repository.py
tests/unit/test_metric_expression_parser.py
tests/unit/test_view_sql_generator.py
tests/integration/test_domains_api.py
tests/integration/test_domain_entities_api.py
tests/integration/test_domain_publishing.py
```

### Frontend Files (New)

```
ui/src/types/domain-modeling.ts
ui/src/lib/domain-modeling-api.ts
ui/src/app/domains/page.tsx
ui/src/app/domains/[id]/page.tsx
ui/src/components/domains/domain-card.tsx
ui/src/components/domains/domain-canvas.tsx
ui/src/components/domains/domain-filters.tsx
ui/src/components/domains/tables-sidebar.tsx
ui/src/components/domains/entity-node.tsx
ui/src/components/domains/table-node.tsx
ui/src/components/domains/relationship-edge.tsx
ui/src/components/domains/entity-panel.tsx
ui/src/components/domains/create-domain-dialog.tsx
ui/src/components/domains/link-table-dialog.tsx
ui/src/components/domains/relationship-editor.tsx
ui/src/components/domains/field-editor.tsx
ui/src/components/domains/metric-editor.tsx
ui/src/components/domains/publish-dialog.tsx
ui/src/components/domains/sql-preview-panel.tsx
tests/e2e/domain-modeling/create-domain.spec.ts
tests/e2e/domain-modeling/table-linking.spec.ts
tests/e2e/domain-modeling/metrics.spec.ts
tests/e2e/domain-modeling/publish.spec.ts
```

### Files to Modify

```
api/main.py                                    # Register domains router
ui/src/components/layout/sidebar.tsx           # Add Domain Modeling nav
ui/src/components/catalog/catalog-tab.tsx      # Show domain views
ui/src/components/bi/editor/data-source-selector.tsx  # Add domain source
docs/CLAUDE.md                                 # Add Domain Modeling overview
docs/api-reference.md                          # Add API docs
```
