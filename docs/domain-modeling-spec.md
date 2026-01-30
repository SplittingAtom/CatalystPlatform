# Domain Modeling Module Specification

**Status**: Draft
**Version**: 0.1.0
**Author**: AI Assistant
**Date**: 2026-01-30

## Executive Summary

The Domain Modeling module introduces a semantic layer to Catalyst, enabling users to create **Business Entities** that abstract physical Iceberg tables into logical business concepts. Through a visual graph-based interface, users define entities, link physical tables, establish relationships, and create composable metrics. The output is automatically generated Iceberg Views that business users can query without understanding the underlying table structure.

## Goals

1. **Business Abstraction**: Shield line-of-business users from physical table complexity
2. **Consistent Metrics**: Ensure metrics like "Revenue" are calculated identically everywhere
3. **Visual Modeling**: Provide an intuitive drag-and-drop interface for building semantic models
4. **View Generation**: Automatically produce queryable Iceberg Views from entity definitions
5. **Composability**: Allow metrics to reference other metrics
6. **Governance**: Integrate with existing GBAC permissions and catalog hierarchy

## Non-Goals (v1)

- Real-time metric computation (views are SQL-based)
- Caching/materialization layer
- Natural language query interface
- Cross-catalog entity relationships

---

## Core Concepts

### 1. Domain

A **Domain** is a logical container for related Business Entities. Domains attach to the Iceberg hierarchy at the **Catalog** or **Namespace** level.

```
Catalog: sales
├── Namespace: bronze (physical tables)
│   ├── customers
│   ├── orders
│   └── products
├── Namespace: silver (physical tables)
├── Namespace: gold (physical tables)
└── Namespace: analytics ← Created by Domain "Sales Analytics"
    ├── customer (generated view)
    ├── order (generated view)
    └── product (generated view)
```

**Properties:**
- `id`: UUID
- `name`: Internal identifier (lowercase, alphanumeric + underscore)
- `namespace`: The namespace name for generated views (e.g., `analytics`, `reporting`)
- `display_name`: Human-readable name
- `description`: Documentation
- `catalog`: Parent catalog name (entities can only reference tables from this catalog)
- `owner_id`: Creator user ID
- `visibility`: `private` | `group` | `public`
- `created_at`, `updated_at`: Timestamps

**Example:**
```
name: sales_analytics
namespace: analytics
catalog: sales
→ Generated views at: sales.analytics.*
```

### 2. Business Entity

A **Business Entity** represents a logical business concept (Customer, Order, Product) composed of one or more physical tables.

**Properties:**
- `id`: UUID
- `domain_id`: Parent domain
- `name`: Unique within domain (lowercase)
- `display_name`: Human-readable name
- `description`: Business definition
- `icon`: Optional icon identifier
- `color`: Optional color for visual distinction
- `primary_table_id`: The "anchor" table for the entity
- `position_x`, `position_y`: Canvas position for UI
- `created_at`, `updated_at`: Timestamps

### 3. Entity Table Link

Links a physical Iceberg table to a Business Entity.

**Properties:**
- `id`: UUID
- `entity_id`: Parent entity
- `table_identifier`: Full table path (`catalog.namespace.table`) - must be in domain's catalog
- `alias`: Short name for use in metric formulas (e.g., `orders`, `items`)
- `role`: `primary` | `dimension` | `fact` | `bridge`
- `primary_key`: Column(s) that uniquely identify rows (JSON array)
- `position_x`, `position_y`: Canvas position relative to entity

**Validation:** `table_identifier` must start with the domain's catalog name.

### 4. Table Relationship

Defines how linked tables join together within an entity.

**Properties:**
- `id`: UUID
- `entity_id`: Parent entity
- `source_table_id`: Entity Table Link ID
- `target_table_id`: Entity Table Link ID
- `source_columns`: Join columns from source (JSON array)
- `target_columns`: Join columns from target (JSON array)
- `join_type`: `inner` | `left` | `right` | `full`
- `cardinality`: `one_to_one` | `one_to_many` | `many_to_one` | `many_to_many`

### 5. Entity Field

A field exposed on the Business Entity, mapped from underlying table columns.

**Properties:**
- `id`: UUID
- `entity_id`: Parent entity
- `name`: Field name exposed to users
- `display_name`: Human-readable label
- `description`: Business definition
- `source_table_id`: Entity Table Link ID
- `source_column`: Physical column name
- `data_type`: Iceberg type
- `is_dimension`: Boolean (groupable field)
- `is_visible`: Boolean (hidden fields for internal use)
- `format`: Display format (e.g., `currency`, `percentage`, `date`)
- `sort_order`: Display order in UI

### 6. Metric

A composable measure attached to a Business Entity.

**Properties:**
- `id`: UUID
- `entity_id`: Parent entity
- `name`: Metric identifier (lowercase)
- `display_name`: Human-readable name
- `description`: Business definition with calculation explanation
- `expression`: SQL expression or formula DSL
- `data_type`: Result type (`long`, `double`, `decimal`)
- `format`: Display format (`currency`, `percentage`, `number`)
- `aggregation`: Default aggregation (`sum`, `avg`, `count`, `min`, `max`, `none`)
- `is_additive`: Boolean (can be summed across dimensions)
- `filters`: Default filters applied (JSON)
- `depends_on`: Array of metric IDs this metric references
- `sort_order`: Display order

**Metric Expression Language:**

```
# Simple aggregation
SUM(orders.amount)

# Filtered aggregation
SUM(orders.amount) WHERE orders.status = 'completed'

# Ratio
SUM(orders.amount) / COUNT(orders.id)

# Composable (referencing other metrics)
${revenue} - ${cost}

# Conditional
CASE WHEN ${orders_count} > 0 THEN ${revenue} / ${orders_count} ELSE 0 END

# Time-based (using special functions)
SUM(orders.amount) FOR PERIOD(current_month)
```

### 7. Generated View

When a Domain is published, each Entity generates an Iceberg View in the domain's namespace.

**View naming convention:**
```
{catalog}.{namespace}.{entity_name}
```

Example: Domain with `catalog=sales`, `namespace=analytics`, Entity `customer`
→ View created at `sales.analytics.customer`

---

## Data Model

### Database Tables (Supabase App DB)

```sql
-- Domains container
CREATE TABLE domains (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(128) NOT NULL,              -- internal identifier
    namespace VARCHAR(128) NOT NULL,         -- namespace for generated views (e.g., 'analytics')
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    catalog VARCHAR(128) NOT NULL,           -- parent catalog
    owner_id UUID NOT NULL REFERENCES users(id),
    visibility VARCHAR(20) DEFAULT 'private',
    status VARCHAR(20) DEFAULT 'draft',      -- draft, published, archived
    version INTEGER DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(catalog, namespace)               -- one domain per catalog.namespace
);

-- Business entities within a domain
CREATE TABLE domain_entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    icon VARCHAR(50),
    color VARCHAR(7), -- hex color
    primary_table_id UUID, -- set after table links created
    position_x FLOAT DEFAULT 0,
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, name)
);

-- Links between entities and physical tables
CREATE TABLE entity_table_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES domain_entities(id) ON DELETE CASCADE,
    table_identifier VARCHAR(512) NOT NULL, -- catalog.namespace.table
    alias VARCHAR(64) NOT NULL,
    role VARCHAR(20) DEFAULT 'dimension', -- primary, dimension, fact, bridge
    primary_key JSONB NOT NULL, -- ["column1", "column2"]
    position_x FLOAT DEFAULT 0,
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, alias)
);

-- Relationships between linked tables
CREATE TABLE entity_table_relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES domain_entities(id) ON DELETE CASCADE,
    source_table_id UUID NOT NULL REFERENCES entity_table_links(id) ON DELETE CASCADE,
    target_table_id UUID NOT NULL REFERENCES entity_table_links(id) ON DELETE CASCADE,
    source_columns JSONB NOT NULL, -- ["customer_id"]
    target_columns JSONB NOT NULL, -- ["id"]
    join_type VARCHAR(10) DEFAULT 'left',
    cardinality VARCHAR(20) DEFAULT 'many_to_one',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Fields exposed on entities
CREATE TABLE entity_fields (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    source_table_id UUID NOT NULL REFERENCES entity_table_links(id) ON DELETE CASCADE,
    source_column VARCHAR(128) NOT NULL,
    data_type VARCHAR(50) NOT NULL,
    is_dimension BOOLEAN DEFAULT false,
    is_visible BOOLEAN DEFAULT true,
    format VARCHAR(50),
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name)
);

-- Metrics (composable measures)
CREATE TABLE entity_metrics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    expression TEXT NOT NULL,
    data_type VARCHAR(50) DEFAULT 'double',
    format VARCHAR(50),
    aggregation VARCHAR(20) DEFAULT 'sum',
    is_additive BOOLEAN DEFAULT true,
    filters JSONB,
    depends_on UUID[], -- references to other metrics
    sort_order INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name)
);

-- Generated views tracking
CREATE TABLE domain_generated_views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    entity_id UUID NOT NULL REFERENCES domain_entities(id) ON DELETE CASCADE,
    view_identifier VARCHAR(512) NOT NULL, -- catalog.namespace.view
    generated_sql TEXT NOT NULL,
    schema JSONB NOT NULL,
    version INTEGER NOT NULL,
    generated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, version)
);

-- Domain version history
CREATE TABLE domain_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    snapshot JSONB NOT NULL, -- full domain state
    change_type VARCHAR(20) NOT NULL, -- create, update, publish
    change_reason TEXT,
    created_by UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, version)
);

-- Indexes
CREATE INDEX idx_domains_catalog ON domains(catalog);
CREATE INDEX idx_domains_owner ON domains(owner_id);
CREATE INDEX idx_entities_domain ON domain_entities(domain_id);
CREATE INDEX idx_table_links_entity ON entity_table_links(entity_id);
CREATE INDEX idx_fields_entity ON entity_fields(entity_id);
CREATE INDEX idx_metrics_entity ON entity_metrics(entity_id);
```

---

## API Design

### Base Path: `/api/domains`

### Domain CRUD

```
GET    /api/domains                     # List domains (with filters)
POST   /api/domains                     # Create domain
GET    /api/domains/{id}                # Get domain details
PUT    /api/domains/{id}                # Update domain
DELETE /api/domains/{id}                # Delete domain (owner only)

GET    /api/domains/{id}/export         # Export domain as JSON
POST   /api/domains/import              # Import domain from JSON
```

### Entity Operations

```
GET    /api/domains/{id}/entities                    # List entities in domain
POST   /api/domains/{id}/entities                    # Create entity
GET    /api/domains/{id}/entities/{entity_id}        # Get entity details
PUT    /api/domains/{id}/entities/{entity_id}        # Update entity
DELETE /api/domains/{id}/entities/{entity_id}        # Delete entity

# Canvas position updates (for drag operations)
PATCH  /api/domains/{id}/entities/{entity_id}/position
```

### Table Links

```
GET    /api/domains/{id}/entities/{entity_id}/tables           # List linked tables
POST   /api/domains/{id}/entities/{entity_id}/tables           # Link table to entity
PUT    /api/domains/{id}/entities/{entity_id}/tables/{link_id} # Update link
DELETE /api/domains/{id}/entities/{entity_id}/tables/{link_id} # Remove link

# Get available tables (for drag source)
GET    /api/domains/available-tables?catalog={catalog}
```

### Relationships

```
GET    /api/domains/{id}/entities/{entity_id}/relationships           # List relationships
POST   /api/domains/{id}/entities/{entity_id}/relationships           # Create relationship
PUT    /api/domains/{id}/entities/{entity_id}/relationships/{rel_id}  # Update relationship
DELETE /api/domains/{id}/entities/{entity_id}/relationships/{rel_id}  # Delete relationship

# Auto-detect possible relationships based on column names/types
GET    /api/domains/{id}/entities/{entity_id}/relationships/suggest
```

### Fields

```
GET    /api/domains/{id}/entities/{entity_id}/fields             # List fields
POST   /api/domains/{id}/entities/{entity_id}/fields             # Add field
PUT    /api/domains/{id}/entities/{entity_id}/fields/{field_id}  # Update field
DELETE /api/domains/{id}/entities/{entity_id}/fields/{field_id}  # Remove field

# Auto-import all columns from linked tables
POST   /api/domains/{id}/entities/{entity_id}/fields/import-all

# Reorder fields
PATCH  /api/domains/{id}/entities/{entity_id}/fields/reorder
```

### Metrics

```
GET    /api/domains/{id}/entities/{entity_id}/metrics              # List metrics
POST   /api/domains/{id}/entities/{entity_id}/metrics              # Create metric
GET    /api/domains/{id}/entities/{entity_id}/metrics/{metric_id}  # Get metric
PUT    /api/domains/{id}/entities/{entity_id}/metrics/{metric_id}  # Update metric
DELETE /api/domains/{id}/entities/{entity_id}/metrics/{metric_id}  # Delete metric

# Validate metric expression
POST   /api/domains/{id}/entities/{entity_id}/metrics/validate

# Preview metric result (sample data)
POST   /api/domains/{id}/entities/{entity_id}/metrics/{metric_id}/preview
```

### View Generation & Publishing

```
# Preview generated SQL without persisting
GET    /api/domains/{id}/entities/{entity_id}/preview-sql

# Publish domain (generates all views)
POST   /api/domains/{id}/publish

# Get publication history
GET    /api/domains/{id}/versions

# Rollback to previous version
POST   /api/domains/{id}/rollback/{version}
```

---

## UI/UX Design

### Navigation

Add "Domain Modeling" to main sidebar navigation:

```
Sidebar:
├── Query
├── Catalog
├── Domain Modeling  ← NEW
├── Ingestion
├── Wrangling
├── Views
├── Insights
├── Functions
└── Settings
```

### Domain List Page (`/domains`)

**Layout:**
- Header with "Create Domain" button
- Filter bar: catalog, status, visibility, search
- Grid/list view of domains
- Each domain card shows:
  - Name and description
  - Catalog attachment
  - Entity count
  - Status badge (Draft/Published)
  - Last updated

### Domain Canvas (`/domains/{id}`)

**Primary Interface: Graph Canvas**

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ ← Back    Sales Domain                              [Preview] [Publish]     │
├─────────────────────────────────────────────────────────────────────────────┤
│ ┌─────────────┐                                                             │
│ │ Tables      │  ┌─────────────────────────────────────────────────────┐   │
│ │ ─────────── │  │                                                     │   │
│ │ 📊 customers│  │     ┌─────────────────┐                             │   │
│ │ 📊 orders   │  │     │   👤 Customer    │                             │   │
│ │ 📊 products │  │     │   ───────────── │                             │   │
│ │ 📊 items    │  │     │   id            │                             │   │
│ │             │  │     │   name          │─────────┐                   │   │
│ │ ─────────── │  │     │   email         │         │                   │   │
│ │ + Entity    │  │     │   ───────────── │         │                   │   │
│ │             │  │     │   Metrics:      │         │                   │   │
│ └─────────────┘  │     │   • lifetime_   │         │ customer_id       │   │
│                  │     │     value       │         │                   │   │
│                  │     │   • order_count │         ▼                   │   │
│                  │     └─────────────────┘   ┌─────────────────┐       │   │
│                  │                           │   🛒 Order       │       │   │
│                  │     ┌───────────┐         │   ─────────────  │       │   │
│                  │     │📊customers│────────▶│   id             │       │   │
│                  │     └───────────┘         │   customer_id    │       │   │
│                  │                           │   total          │       │   │
│                  │     ┌───────────┐         │   status         │       │   │
│                  │     │📊 orders  │────────▶│   ─────────────  │       │   │
│                  │     └───────────┘         │   Metrics:       │       │   │
│                  │                           │   • revenue      │       │   │
│                  │                           │   • avg_order    │       │   │
│                  │                           └─────────────────┘       │   │
│                  │                                                     │   │
│                  └─────────────────────────────────────────────────────┘   │
├─────────────────────────────────────────────────────────────────────────────┤
│ Properties Panel (right sidebar when entity/table selected)                 │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Canvas Interactions

| Action | Behavior |
|--------|----------|
| **Click "+ Entity"** | Creates new entity node at canvas center |
| **Drag table from sidebar** | Drops table node onto canvas |
| **Drag table onto entity** | Links table to entity, opens relationship dialog |
| **Click entity node** | Opens entity detail panel (fields, metrics) |
| **Drag between table nodes** | Creates relationship line |
| **Click relationship line** | Opens relationship editor |
| **Double-click entity** | Opens full entity editor modal |
| **Right-click node** | Context menu (delete, duplicate, etc.) |
| **Scroll wheel** | Zoom canvas |
| **Click + drag canvas** | Pan view |

### Entity Detail Panel (Right Sidebar)

When an entity is selected:

```
┌─────────────────────────────────┐
│ 👤 Customer                     │
│ ════════════════════════════════│
│                                 │
│ ┌─ General ──────────────────┐  │
│ │ Name: customer             │  │
│ │ Display: Customer          │  │
│ │ Description: [edit]        │  │
│ └────────────────────────────┘  │
│                                 │
│ ┌─ Linked Tables (2) ────────┐  │
│ │ 📊 customers (primary)     │  │
│ │ 📊 customer_addresses      │  │
│ │ [+ Add Table]              │  │
│ └────────────────────────────┘  │
│                                 │
│ ┌─ Fields (12) ──────────────┐  │
│ │ ☑ id           string      │  │
│ │ ☑ name         string  📊  │  │
│ │ ☑ email        string      │  │
│ │ ☐ internal_id  string      │  │
│ │ [+ Add Field] [Import All] │  │
│ └────────────────────────────┘  │
│                                 │
│ ┌─ Metrics (3) ──────────────┐  │
│ │ 💰 lifetime_value   $      │  │
│ │ 📈 order_count      #      │  │
│ │ 📊 avg_order_value  $      │  │
│ │ [+ Add Metric]             │  │
│ └────────────────────────────┘  │
│                                 │
│ [View Generated SQL]            │
└─────────────────────────────────┘
```

### Metric Editor Modal

```
┌──────────────────────────────────────────────────────────┐
│ Create Metric                                       [X]  │
├──────────────────────────────────────────────────────────┤
│                                                          │
│ Name:         [lifetime_value        ]                   │
│ Display Name: [Lifetime Value        ]                   │
│ Description:  [Total revenue from customer across all   ]│
│               [orders                                   ]│
│                                                          │
│ ┌─ Expression ─────────────────────────────────────────┐ │
│ │ SUM(orders.total) WHERE orders.status = 'completed'  │ │
│ │                                                      │ │
│ │ Available fields:        Available metrics:          │ │
│ │ • orders.total           • ${order_count}            │ │
│ │ • orders.status          • ${avg_order_value}        │ │
│ │ • orders.created_at                                  │ │
│ │ • customers.id                                       │ │
│ └──────────────────────────────────────────────────────┘ │
│                                                          │
│ Data Type:    [double     ▼]                             │
│ Format:       [currency   ▼]  Preview: $1,234.56         │
│ Aggregation:  [sum        ▼]                             │
│ ☑ Is Additive (can be summed across dimensions)          │
│                                                          │
│ ┌─ Preview Result ─────────────────────────────────────┐ │
│ │ Sample: $45,230.00 (based on 100 row sample)         │ │
│ └──────────────────────────────────────────────────────┘ │
│                                                          │
│                              [Cancel]  [Validate] [Save] │
└──────────────────────────────────────────────────────────┘
```

### Relationship Editor

```
┌──────────────────────────────────────────────────────────┐
│ Define Relationship                                 [X]  │
├──────────────────────────────────────────────────────────┤
│                                                          │
│  ┌─────────────┐              ┌─────────────┐            │
│  │  customers  │─────────────▶│   orders    │            │
│  └─────────────┘              └─────────────┘            │
│                                                          │
│  Source Column:    [id           ▼]                      │
│  Target Column:    [customer_id  ▼]                      │
│                                                          │
│  Join Type:        ○ Inner  ● Left  ○ Right  ○ Full      │
│                                                          │
│  Cardinality:      ● One to Many                         │
│                    ○ Many to One                         │
│                    ○ One to One                          │
│                    ○ Many to Many                        │
│                                                          │
│  ⚡ Auto-detected: customers.id → orders.customer_id     │
│                                                          │
│                                    [Cancel]  [Save]      │
└──────────────────────────────────────────────────────────┘
```

### Publish Flow

```
┌──────────────────────────────────────────────────────────┐
│ Publish Domain: Sales Domain                        [X]  │
├──────────────────────────────────────────────────────────┤
│                                                          │
│ This will generate the following views:                  │
│                                                          │
│ ┌────────────────────────────────────────────────────┐   │
│ │ ✓ sales.sales_domain.customer                      │   │
│ │   12 fields, 3 metrics                             │   │
│ │                                                    │   │
│ │ ✓ sales.sales_domain.order                         │   │
│ │   8 fields, 4 metrics                              │   │
│ │                                                    │   │
│ │ ✓ sales.sales_domain.product                       │   │
│ │   6 fields, 2 metrics                              │   │
│ └────────────────────────────────────────────────────┘   │
│                                                          │
│ ⚠️  Existing views will be updated (version 2 → 3)       │
│                                                          │
│ Change reason: [Added customer lifetime value metric   ] │
│                                                          │
│                              [Cancel]  [Preview] [Publish]│
└──────────────────────────────────────────────────────────┘
```

---

## View Generation Logic

### SQL Generation Algorithm

For each Entity, generate a view that:

1. **Builds the FROM clause** with all linked tables and their relationships
2. **Selects all visible fields** with aliases
3. **Computes all metrics** as calculated columns

**Example Entity → Generated SQL:**

Entity: `Customer`
- Primary table: `sales.bronze.customers` (alias: `c`)
- Linked table: `sales.bronze.orders` (alias: `o`)
- Relationship: `c.id = o.customer_id` (LEFT JOIN)
- Fields: `c.id`, `c.name`, `c.email`, `c.created_at`
- Metrics:
  - `order_count`: `COUNT(o.id)`
  - `lifetime_value`: `SUM(o.total) FILTER (WHERE o.status = 'completed')`
  - `avg_order_value`: `${lifetime_value} / NULLIF(${order_count}, 0)`

**Generated SQL:**

```sql
SELECT
    -- Fields
    c.id AS id,
    c.name AS name,
    c.email AS email,
    c.created_at AS created_at,

    -- Metrics
    COUNT(o.id) AS order_count,
    SUM(o.total) FILTER (WHERE o.status = 'completed') AS lifetime_value,
    (SUM(o.total) FILTER (WHERE o.status = 'completed')) /
        NULLIF(COUNT(o.id), 0) AS avg_order_value

FROM sales.bronze.customers c
LEFT JOIN sales.bronze.orders o ON c.id = o.customer_id

GROUP BY c.id, c.name, c.email, c.created_at
```

### Metric Expression Parser

The metric expression language needs to be parsed and converted to SQL:

| Expression | SQL Output |
|------------|-----------|
| `SUM(orders.total)` | `SUM(o.total)` |
| `COUNT(orders.id)` | `COUNT(o.id)` |
| `${revenue} - ${cost}` | `(SUM(o.revenue)) - (SUM(o.cost))` |
| `SUM(x) WHERE status = 'active'` | `SUM(x) FILTER (WHERE status = 'active')` |
| `AVG(orders.total)` | `AVG(o.total)` |

**Supported Functions:**
- Aggregations: `SUM`, `COUNT`, `AVG`, `MIN`, `MAX`, `COUNT DISTINCT`
- Math: `+`, `-`, `*`, `/`, `ROUND`, `ABS`, `NULLIF`
- Conditional: `CASE WHEN`, `COALESCE`, `NULLIF`
- Filters: `WHERE` clause (converted to `FILTER`)

---

## Technology Choices

### Canvas Library Options

| Library | Pros | Cons |
|---------|------|------|
| **React Flow** | Popular, maintained, good DX | Bundle size |
| **xyflow** | React Flow successor, lighter | Newer |
| **Excalidraw** | Beautiful, whiteboard feel | Overkill for structured data |
| **Custom SVG** | Full control | Development time |

**Recommendation**: **React Flow** - battle-tested, excellent documentation, supports all required interactions.

### State Management

- Use **Zustand** for canvas state (positions, selections, zoom)
- Use **React Query** for API data (entities, metrics)
- Optimistic updates for smooth drag interactions

---

## Integration Points

### Existing Modules

| Module | Integration |
|--------|-------------|
| **Catalog** | Browse tables to link; generated views appear in catalog tree |
| **Views** | Generated views stored using existing Views infrastructure |
| **Query** | Query generated views like any table/view |
| **Insights/BI** | Use entity metrics in dashboard charts |
| **GBAC** | Domain permissions follow existing group-based model |

### Feature Flag

```sql
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('domain_modeling_enabled', true, 'Enable Domain Modeling semantic layer');
```

---

## Future Enhancements (v2+)

1. **Time Intelligence**: Built-in YTD, MTD, prior period functions
2. **Hierarchies**: Define drill paths (Year → Quarter → Month)
3. **Calculated Dimensions**: Virtual grouping columns
4. **Row-Level Security**: Filter data based on user attributes
5. **Metric Lineage**: Visualize metric dependencies
6. **Natural Language Queries**: "Show me revenue by region"
7. **Materialized Metrics**: Pre-compute expensive metrics
8. **Cross-Domain References**: Link entities across domains
9. **Metric Certification**: Mark metrics as "official"
10. **Usage Analytics**: Track which metrics are used most

---

## Implementation Phases

### Phase 1: Foundation
- [ ] Database schema creation
- [ ] Domain CRUD API
- [ ] Entity CRUD API
- [ ] Basic UI: domain list, create domain

### Phase 2: Canvas & Linking
- [ ] React Flow canvas integration
- [ ] Table linking (drag & drop)
- [ ] Relationship definition
- [ ] Entity detail panel

### Phase 3: Fields & Metrics
- [ ] Field management
- [ ] Metric expression parser
- [ ] Metric editor UI
- [ ] Expression validation

### Phase 4: View Generation
- [ ] SQL generation engine
- [ ] Preview functionality
- [ ] Publish flow
- [ ] Integration with Views module

### Phase 5: Polish & Integration
- [ ] Catalog tree integration
- [ ] BI/Insights integration
- [ ] Import/export
- [ ] Documentation

---

## Design Decisions

### Namespace Strategy: Catalog-Level Domain Namespace

Domains attach at the **catalog level** and create their own namespace for generated views. This cleanly separates physical data tiers from the semantic layer:

```
Catalog: sales
├── bronze/          (physical tables - raw)
│   ├── customers
│   ├── orders
│   └── order_items
├── silver/          (physical tables - cleaned)
├── gold/            (physical tables - aggregated)
└── analytics/       ← Domain namespace (user-defined name)
    ├── customer     (generated view)
    ├── order        (generated view)
    └── product      (generated view)
```

**Benefits:**
- Clear separation between physical and semantic layers
- User controls the namespace name (e.g., `analytics`, `reporting`, `metrics`, `bi`)
- No naming collisions with existing tables/views
- Business users query from the domain namespace without touching raw tables

**View identifier format:** `{catalog}.{namespace}.{entity_name}`

Example: Domain "Sales Analytics" with `namespace: analytics` in catalog `sales`
- Entity `customer` → `sales.analytics.customer`
- Entity `order` → `sales.analytics.order`
- Entity `product` → `sales.analytics.product`

---

### Single-Catalog Constraint

Entities within a domain can **only** reference tables from the domain's parent catalog.

```
Domain: Sales Analytics
├── catalog: sales
├── namespace: analytics
└── Entities can ONLY link tables from: sales.*.*
```

**Rationale:**
- Simplifies query generation (no cross-catalog joins)
- Clearer data governance boundaries
- Aligns with typical data organization (one catalog = one data domain)
- Avoids complexity of cross-catalog permissions

**Enforcement:**
- API validates `table_identifier` starts with domain's catalog
- UI only shows tables from the parent catalog in the drag source

If cross-catalog analysis is needed, users should:
1. Create separate domains per catalog
2. Use the Query module for ad-hoc cross-catalog joins
3. Create physical tables that consolidate data from multiple catalogs

---

## Open Questions

1. **Metric aggregation context**: How to handle metrics that need different aggregation in different contexts (e.g., daily vs monthly)?

2. **Schema evolution**: When underlying table schema changes, how to handle entity field updates?

3. **Permissions granularity**: Per-domain, per-entity, or per-field permissions?

---

## References

- [Apache Iceberg View Specification](https://iceberg.apache.org/view-spec/)
- [dbt Semantic Layer](https://docs.getdbt.com/docs/build/sl-getting-started)
- [Cube.js Data Modeling](https://cube.dev/docs/product/data-modeling)
- [LookML Reference](https://cloud.google.com/looker/docs/lookml-reference)
- [React Flow Documentation](https://reactflow.dev/)
