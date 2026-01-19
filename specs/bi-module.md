# BI Module Specification

## Overview

The BI (Business Intelligence) module extends the Catalyst Data Platform with self-service analytics capabilities, enabling users to create, share, and consume interactive dashboards built on top of Iceberg tables.

### Goals

1. **Self-Service Analytics**: Enable business users to build dashboards without SQL expertise
2. **Real-Time Insights**: Query live Iceberg tables with auto-refresh capabilities
3. **Collaboration**: Share dashboards via links with configurable permissions
4. **Integration**: Leverage existing Query infrastructure (DuckDB) and Visual Query Builder
5. **Extensibility**: Support custom chart types and data transformations

### Non-Goals

- Real-time streaming data (batch/refresh model only)
- Embedded analytics for external applications (Phase 1)
- Natural language query interface (future consideration)
- Mobile-optimized experience (desktop-first)

---

## User Stories

### Dashboard Creator

| ID | Story | Priority |
|----|-------|----------|
| UC-1 | As a data analyst, I want to create a new dashboard so I can visualize key metrics | Must Have |
| UC-2 | As a data analyst, I want to add charts to my dashboard using SQL queries | Must Have |
| UC-3 | As a data analyst, I want to use the Visual Query Builder to create chart data sources | Must Have |
| UC-4 | As a data analyst, I want to resize and rearrange charts on my dashboard | Must Have |
| UC-5 | As a data analyst, I want to configure chart appearance (colors, labels, legends) | Must Have |
| UC-6 | As a data analyst, I want to set auto-refresh intervals for my dashboard | Should Have |
| UC-7 | As a data analyst, I want to add global filters that apply to all charts | Should Have |
| UC-8 | As a data analyst, I want to duplicate an existing dashboard as a starting point | Should Have |

### Dashboard Consumer

| ID | Story | Priority |
|----|-------|----------|
| UV-1 | As a business user, I want to view shared dashboards without editing them | Must Have |
| UV-2 | As a business user, I want to interact with charts (hover, zoom, filter) | Must Have |
| UV-3 | As a business user, I want to export dashboard data to CSV | Should Have |
| UV-4 | As a business user, I want to download dashboard as PDF/PNG | Could Have |

### Dashboard Administrator

| ID | Story | Priority |
|----|-------|----------|
| UA-1 | As a platform admin, I want to see all dashboards in the system | Should Have |
| UA-2 | As a platform admin, I want to manage share links and permissions | Should Have |
| UA-3 | As a platform admin, I want to set resource limits (query timeout, refresh rate) | Could Have |

---

## Architecture

### System Context

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Catalyst Platform                               │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────┐ ┌───────────┐ ┌───────────┐ ┌─────────┐ ┌────────┐ ┌────────┐ │
│  │ Catalog │ │ Ingestion │ │ Wrangling │ │  Query  │ │   BI   │ │  Logs  │ │
│  └─────────┘ └───────────┘ └───────────┘ └─────────┘ └────────┘ └────────┘ │
│                                               │            │                │
│                                               └──────┬─────┘                │
│                                                      │                      │
│  ┌───────────────────────────────────────────────────┴───────────────────┐  │
│  │                         Query Engine (DuckDB)                          │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
│                                      │                                      │
│  ┌───────────────────────────────────┴───────────────────────────────────┐  │
│  │                      Data Layer (Iceberg + S3)                         │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Component Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           BI Module (Frontend)                               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐      │
│  │  Dashboard List  │    │ Dashboard Editor │    │  Dashboard View  │      │
│  │                  │    │                  │    │   (Read-only)    │      │
│  │  - Grid of cards │    │  - Grid layout   │    │                  │      │
│  │  - Search/filter │    │  - Add/remove    │    │  - Shared view   │      │
│  │  - Create new    │    │  - Drag/resize   │    │  - Interactivity │      │
│  └──────────────────┘    └──────────────────┘    └──────────────────┘      │
│           │                       │                       │                 │
│           └───────────────────────┼───────────────────────┘                 │
│                                   │                                         │
│  ┌────────────────────────────────┴────────────────────────────────────┐   │
│  │                         Chart Components                             │   │
│  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐       │   │
│  │  │   Bar   │ │  Line   │ │   Pie   │ │   KPI   │ │  Table  │  ...  │   │
│  │  └─────────┘ └─────────┘ └─────────┘ └─────────┘ └─────────┘       │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                   │                                         │
│  ┌────────────────────────────────┴────────────────────────────────────┐   │
│  │                        Chart Builder Dialog                          │   │
│  │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐     │   │
│  │  │   Data Source   │  │  Chart Config   │  │    Preview      │     │   │
│  │  │  (SQL/Visual)   │  │  (Type/Style)   │  │   (Live)        │     │   │
│  │  └─────────────────┘  └─────────────────┘  └─────────────────┘     │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           BI Module (Backend)                                │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │  Dashboard API  │  │    Chart API    │  │   Sharing API   │             │
│  │                 │  │                 │  │                 │             │
│  │  CRUD ops       │  │  CRUD ops       │  │  Generate link  │             │
│  │  List/Search    │  │  Execute query  │  │  Validate token │             │
│  │  Duplicate      │  │  Cache results  │  │  Track access   │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
│           │                    │                    │                       │
│           └────────────────────┼────────────────────┘                       │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    Existing Query Engine                             │   │
│  │                    POST /query/sql                                   │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                │                                            │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    PostgreSQL (Metadata)                             │   │
│  │    bi_dashboards │ bi_charts │ bi_share_links │ bi_templates        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Frontend Component Hierarchy

```
bi-tab.tsx (Main BI Tab)
├── dashboard-list.tsx (Dashboard gallery)
│   ├── dashboard-card.tsx (Individual dashboard card)
│   ├── create-dashboard-dialog.tsx (New dashboard modal)
│   └── dashboard-search.tsx (Search and filter)
│
├── dashboard-editor.tsx (Dashboard builder)
│   ├── dashboard-header.tsx (Title, actions, share button)
│   ├── dashboard-grid.tsx (react-grid-layout container)
│   │   └── chart-widget.tsx (Individual chart in grid)
│   ├── chart-builder-dialog.tsx (Full-screen chart editor)
│   │   ├── data-source-panel.tsx (SQL or Visual mode)
│   │   │   ├── sql-editor.tsx (Reuse from Query module)
│   │   │   └── visual-builder.tsx (Reuse from Query module)
│   │   ├── chart-type-selector.tsx (Chart type grid)
│   │   ├── chart-config-panel.tsx (Axes, colors, labels)
│   │   └── chart-preview.tsx (Live preview)
│   ├── global-filters-panel.tsx (Dashboard-wide filters)
│   └── dashboard-settings-dialog.tsx (Auto-refresh, etc.)
│
├── dashboard-viewer.tsx (Read-only view for shared dashboards)
│   ├── dashboard-grid.tsx (Same grid, non-editable)
│   └── chart-widget.tsx (Interactive but not configurable)
│
└── share-dashboard-dialog.tsx (Share link generation)
```

---

## UI/UX Design

### Header Integration

The BI tab will be added to the Workload Bar:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ BI │   │ Logs │ ● API │ ☀ │
│        └──────────────────────────────────────────────┘   └───────┘ └─────┘└───┘
│                     Workload Bar                          System   Status Theme
└─────────────────────────────────────────────────────────────────────────────┘
```

### Dashboard List View

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  BI Dashboards                                          [+ New Dashboard]   │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐                                                        │
│  │ 🔍 Search...    │  [All] [My Dashboards] [Shared with Me]               │
│  └─────────────────┘                                                        │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐          │
│  │ ┌──────────────┐ │  │ ┌──────────────┐ │  │ ┌──────────────┐ │          │
│  │ │   Preview    │ │  │ │   Preview    │ │  │ │   Preview    │ │          │
│  │ │   Thumbnail  │ │  │ │   Thumbnail  │ │  │ │   Thumbnail  │ │          │
│  │ └──────────────┘ │  │ └──────────────┘ │  │ └──────────────┘ │          │
│  │ Sales Dashboard  │  │ User Analytics   │  │ Inventory KPIs   │          │
│  │ Updated 2h ago   │  │ Updated 1d ago   │  │ Updated 5m ago   │          │
│  │ 📊 6 charts      │  │ 📊 4 charts      │  │ 📊 8 charts      │          │
│  └──────────────────┘  └──────────────────┘  └──────────────────┘          │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Dashboard Editor

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  ← Back │ Sales Dashboard                    [⟳ Auto-refresh ▾] [Share] [⋮]│
├─────────────────────────────────────────────────────────────────────────────┤
│  [+ Add Chart]  [Global Filters ▾]                                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────────────────────┐  ┌─────────────────────────────────┐  │
│  │  Total Revenue          $1.2M  │  │  Monthly Trend                   │  │
│  │  ▲ 12% vs last month           │  │  📈 [Line chart visualization]   │  │
│  │         [KPI Card]             │  │                                   │  │
│  └─────────────────────────────────┘  └─────────────────────────────────┘  │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Revenue by Region                                                    │  │
│  │  [Bar chart visualization]                                            │  │
│  │                                                                        │  │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│  ┌─────────────────────────┐  ┌─────────────────────────────────────────┐  │
│  │  Top Products           │  │  Sales by Category                       │  │
│  │  [Table visualization]  │  │  [Pie chart visualization]              │  │
│  │                         │  │                                          │  │
│  └─────────────────────────┘  └─────────────────────────────────────────┘  │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Chart Builder Dialog

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Add Chart                                                          [✕]    │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌───────────────────────────────────┐  ┌─────────────────────────────────┐│
│  │ Data Source                       │  │ Preview                          ││
│  │ ┌─────────────────────────────┐  │  │                                   ││
│  │ │ [SQL] [Visual]              │  │  │  ┌─────────────────────────────┐ ││
│  │ └─────────────────────────────┘  │  │  │                             │ ││
│  │                                   │  │  │    [Chart Preview]          │ ││
│  │ SELECT region, SUM(revenue)      │  │  │                             │ ││
│  │ FROM sales.gold.transactions     │  │  │                             │ ││
│  │ GROUP BY region                  │  │  │                             │ ││
│  │ ORDER BY SUM(revenue) DESC       │  │  └─────────────────────────────┘ ││
│  │                                   │  │                                   ││
│  │ [▶ Run Query]                    │  │  Rows: 8 | Columns: 2             ││
│  └───────────────────────────────────┘  └─────────────────────────────────┘│
│  ┌───────────────────────────────────┐  ┌─────────────────────────────────┐│
│  │ Chart Type                        │  │ Configuration                    ││
│  │ ┌─────┐ ┌─────┐ ┌─────┐ ┌─────┐ │  │                                   ││
│  │ │ Bar │ │Line │ │ Pie │ │ KPI │ │  │ Title: Revenue by Region          ││
│  │ └─────┘ └─────┘ └─────┘ └─────┘ │  │ X-Axis: region                    ││
│  │ ┌─────┐ ┌─────┐ ┌─────┐ ┌─────┐ │  │ Y-Axis: sum_revenue               ││
│  │ │Area │ │Sctr │ │Gauge│ │Table│ │  │ Colors: [Auto] [Custom...]        ││
│  │ └─────┘ └─────┘ └─────┘ └─────┘ │  │ Legend: [✓] Show                  ││
│  └───────────────────────────────────┘  └─────────────────────────────────┘│
├─────────────────────────────────────────────────────────────────────────────┤
│                                                    [Cancel]  [Add to Dashboard]│
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Chart Types

### Phase 1 Chart Types

| Type | Use Case | Data Requirements |
|------|----------|-------------------|
| **Bar** | Compare values across categories | 1 dimension, 1+ measures |
| **Line** | Show trends over time | 1 time dimension, 1+ measures |
| **Area** | Show cumulative trends | 1 time dimension, 1+ measures |
| **Pie** | Show proportions | 1 dimension, 1 measure |
| **Donut** | Show proportions with center stat | 1 dimension, 1 measure |
| **KPI Card** | Single metric display | 1 measure, optional comparison |
| **Table** | Detailed data view | Any columns |
| **Scatter** | Correlation analysis | 2 measures, optional dimension |
| **Gauge** | Progress toward goal | 1 measure, target value |
| **Treemap** | Hierarchical proportions | 1-2 dimensions, 1 measure |

### Phase 2 Chart Types (Future)

- Heatmap, Funnel, Sankey, Word Cloud, Candlestick, Radar, Waterfall

---

## Data Model

### PostgreSQL Schema

```sql
-- Dashboard metadata
CREATE TABLE bi_dashboards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    owner_id VARCHAR(255), -- Future: user ID
    thumbnail_url TEXT,
    layout JSONB NOT NULL DEFAULT '[]', -- react-grid-layout config
    global_filters JSONB DEFAULT '[]',
    settings JSONB DEFAULT '{}', -- auto_refresh_seconds, theme, etc.
    is_template BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Chart definitions
CREATE TABLE bi_charts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    chart_type VARCHAR(50) NOT NULL,
    data_source JSONB NOT NULL, -- {type: "sql"|"visual", query: string, visual_config?: {...}}
    chart_config JSONB NOT NULL, -- {x_axis, y_axis, colors, legend, ...}
    cached_data JSONB, -- Last query result for quick loading
    cached_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Share links
CREATE TABLE bi_share_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    token VARCHAR(64) UNIQUE NOT NULL, -- Cryptographically secure token
    permissions VARCHAR(20) DEFAULT 'view', -- 'view', 'interact', 'export'
    expires_at TIMESTAMP WITH TIME ZONE,
    password_hash VARCHAR(255), -- Optional password protection
    access_count INTEGER DEFAULT 0,
    last_accessed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    created_by VARCHAR(255) -- Future: user ID
);

-- Pre-built templates
CREATE TABLE bi_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    category VARCHAR(100), -- 'sales', 'marketing', 'finance', etc.
    thumbnail_url TEXT,
    dashboard_config JSONB NOT NULL, -- Complete dashboard definition
    required_tables TEXT[], -- Tables user must have access to
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Indexes
CREATE INDEX idx_bi_dashboards_owner ON bi_dashboards(owner_id);
CREATE INDEX idx_bi_charts_dashboard ON bi_charts(dashboard_id);
CREATE INDEX idx_bi_share_links_token ON bi_share_links(token);
CREATE INDEX idx_bi_share_links_dashboard ON bi_share_links(dashboard_id);
```

### TypeScript Interfaces

```typescript
// types/bi.ts

export interface Dashboard {
  id: string;
  name: string;
  description?: string;
  ownerId?: string;
  thumbnailUrl?: string;
  layout: GridLayout.Layout[];
  globalFilters: GlobalFilter[];
  settings: DashboardSettings;
  isTemplate: boolean;
  createdAt: string;
  updatedAt: string;
  charts?: Chart[]; // Populated when loading full dashboard
}

export interface DashboardSettings {
  autoRefreshSeconds?: number; // null = no auto-refresh
  theme?: 'light' | 'dark' | 'tokyo-night' | 'inherit';
  defaultTimeRange?: string; // 'last_7_days', 'last_30_days', etc.
}

export interface Chart {
  id: string;
  dashboardId: string;
  name: string;
  chartType: ChartType;
  dataSource: DataSource;
  chartConfig: ChartConfig;
  cachedData?: QueryResult;
  cachedAt?: string;
  createdAt: string;
  updatedAt: string;
}

export type ChartType =
  | 'bar' | 'line' | 'area' | 'pie' | 'donut'
  | 'kpi' | 'table' | 'scatter' | 'gauge' | 'treemap';

export interface DataSource {
  type: 'sql' | 'visual';
  query: string; // SQL query string
  visualConfig?: VisualQueryState; // From visual builder
}

export interface ChartConfig {
  // Common
  title?: string;
  subtitle?: string;
  showLegend?: boolean;
  legendPosition?: 'top' | 'bottom' | 'left' | 'right';
  colorScheme?: string; // Predefined palette name
  customColors?: string[]; // Custom color array

  // Axis charts (bar, line, area, scatter)
  xAxis?: AxisConfig;
  yAxis?: AxisConfig;

  // KPI specific
  valueColumn?: string;
  comparisonColumn?: string;
  comparisonLabel?: string;
  format?: 'number' | 'currency' | 'percent';
  prefix?: string;
  suffix?: string;

  // Gauge specific
  minValue?: number;
  maxValue?: number;
  thresholds?: { value: number; color: string }[];

  // Pie/Donut specific
  labelColumn?: string;
  valueColumn?: string;
  showLabels?: boolean;
  showPercentages?: boolean;
}

export interface AxisConfig {
  column: string;
  label?: string;
  format?: string;
  min?: number;
  max?: number;
}

export interface GlobalFilter {
  id: string;
  column: string;
  table: string;
  filterType: 'select' | 'multi-select' | 'date-range' | 'number-range';
  label: string;
  defaultValue?: unknown;
}

export interface ShareLink {
  id: string;
  dashboardId: string;
  token: string;
  permissions: 'view' | 'interact' | 'export';
  expiresAt?: string;
  hasPassword: boolean;
  accessCount: number;
  lastAccessedAt?: string;
  createdAt: string;
  url: string; // Computed: base_url/bi/shared/{token}
}

export interface QueryResult {
  columns: string[];
  rows: Record<string, unknown>[];
  rowCount: number;
  executionTimeMs: number;
}
```

---

## API Endpoints

### Dashboard Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/dashboards` | List all dashboards |
| POST | `/bi/dashboards` | Create new dashboard |
| GET | `/bi/dashboards/{id}` | Get dashboard with charts |
| PUT | `/bi/dashboards/{id}` | Update dashboard |
| DELETE | `/bi/dashboards/{id}` | Delete dashboard |
| POST | `/bi/dashboards/{id}/duplicate` | Duplicate dashboard |

### Chart Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/bi/dashboards/{id}/charts` | Add chart to dashboard |
| PUT | `/bi/charts/{id}` | Update chart |
| DELETE | `/bi/charts/{id}` | Remove chart |
| POST | `/bi/charts/{id}/duplicate` | Duplicate chart |
| POST | `/bi/charts/{id}/execute` | Execute chart query |
| POST | `/bi/charts/preview` | Preview chart (without saving) |

### Sharing Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/bi/dashboards/{id}/share` | Generate share link |
| GET | `/bi/shared/{token}` | Access shared dashboard |
| DELETE | `/bi/share-links/{id}` | Revoke share link |
| GET | `/bi/dashboards/{id}/share-links` | List share links for dashboard |

### Template Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/templates` | List available templates |
| POST | `/bi/templates/{id}/create` | Create dashboard from template |

---

## Integration Points

### Reusing Existing Components

| Component | Location | Usage in BI Module |
|-----------|----------|-------------------|
| SQL Editor | `ui/src/components/query/sql-editor.tsx` | Chart data source editor |
| Visual Builder | `ui/src/components/query/visual-builder/` | Alternative data source |
| Table Tree | `ui/src/components/query/table-tree.tsx` | Table browser in chart builder |
| Results Panel | `ui/src/components/query/results-panel.tsx` | Data preview in chart builder |

### Reusing Existing APIs

| Endpoint | Usage |
|----------|-------|
| `POST /query/sql` | Execute chart queries |
| `GET /tables` | List available tables |
| `GET /catalog/tree` | Browse catalog in chart builder |

### Shared Utilities

- `ui/src/lib/api.ts` - API client patterns
- `ui/src/lib/utils.ts` - Common utilities
- `ui/src/components/ui/*` - shadcn/ui components

---

## Security Considerations

### Share Link Security

1. **Token Generation**: Use `crypto.randomBytes(32).toString('hex')` for 64-char tokens
2. **Token Storage**: Store hashed tokens, compare with timing-safe equality
3. **Expiration**: Default 7-day expiry, configurable up to 90 days
4. **Password Protection**: Optional bcrypt-hashed password
5. **Rate Limiting**: 100 requests/minute per token

### Query Security

1. **SQL Injection**: Leverage existing DuckDB query sandboxing
2. **Resource Limits**: Query timeout (30s default), result size limits (100k rows)
3. **Table Access**: Future integration with row-level security

### Data Security

1. **No PII in URLs**: Dashboard IDs, not names, in URLs
2. **Audit Logging**: Log all share link creations and accesses
3. **Cache Invalidation**: Clear cached data when source tables change

---

## Implementation Phases

### Phase 1: Foundation (Week 1-2)

**Backend:**
- Database migrations for bi_* tables
- Dashboard CRUD endpoints
- Chart CRUD endpoints
- Basic query execution integration

**Frontend:**
- BI tab in workload bar
- Dashboard list view
- Create/edit dashboard dialog
- Basic dashboard grid (static layout)

### Phase 2: Chart Builder (Week 3-4)

**Backend:**
- Chart preview endpoint
- Query caching infrastructure

**Frontend:**
- Chart builder dialog
- SQL data source integration
- Visual data source integration
- Chart type selector
- Basic chart configuration panel

### Phase 3: Visualizations (Week 5)

**Frontend:**
- Integrate Recharts library
- Implement 10 chart types
- Chart interactivity (hover, tooltips)
- Responsive chart sizing

### Phase 4: Dashboard Features (Week 6)

**Backend:**
- Auto-refresh infrastructure
- Global filter application

**Frontend:**
- Drag-and-drop grid layout (react-grid-layout)
- Auto-refresh controls
- Global filters panel
- Dashboard settings dialog
- Export to CSV

### Phase 5: Sharing (Week 7)

**Backend:**
- Share link generation
- Token validation
- Access tracking

**Frontend:**
- Share dashboard dialog
- Read-only dashboard viewer
- Password protection UI

### Phase 6: Polish & Templates (Week 8)

**Backend:**
- Template CRUD
- Performance optimization

**Frontend:**
- Template gallery
- Dashboard duplication
- Thumbnail generation
- Error handling & loading states
- Accessibility improvements

---

## Technical Decisions

### Charting Library: Recharts

**Rationale:**
- React-native, composable components
- Good TypeScript support
- Lightweight (~45KB gzipped)
- Active maintenance
- Sufficient chart types for Phase 1

**Alternatives Considered:**
- **Nivo**: More chart types, but heavier (~150KB)
- **Chart.js + react-chartjs-2**: Canvas-based, less React-idiomatic
- **Apache ECharts**: Most powerful, but complex API (~800KB)
- **Tremor**: Beautiful defaults, but limited customization

### Grid Layout: react-grid-layout

**Rationale:**
- Battle-tested (used by Grafana, Metabase)
- Drag, resize, responsive out of the box
- Serializable layout for persistence
- MIT licensed

### State Management

**Approach:** React Context + useReducer for dashboard editor

- Enables undo/redo via action history
- Scoped to BI module (not global)
- Matches pattern in Visual Pipeline Builder

### Caching Strategy

**Phase 1:** No caching (always fresh data)
**Phase 2:** Client-side cache (5-minute TTL)
**Phase 3:** Server-side cache with invalidation

---

## Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Recharts limitations for advanced charts | Medium | Medium | Evaluate Nivo/ECharts migration path |
| Slow queries blocking dashboard load | High | High | Query timeouts, parallel execution, caching |
| Grid layout performance with many charts | Low | Medium | Virtualization, lazy loading |
| Share link token brute force | Low | High | Rate limiting, long tokens, monitoring |
| Stale cached data | Medium | Medium | Clear cache on table changes, show cache age |

---

## Success Metrics

| Metric | Target |
|--------|--------|
| Dashboard creation time | < 5 minutes for simple dashboard |
| Chart render time | < 500ms for cached data |
| Share link creation | < 2 seconds |
| Concurrent dashboards | 100+ without degradation |
| User adoption | 50% of active users within 3 months |

---

## Open Questions

1. **Authentication Integration**: How should dashboard ownership work before auth is implemented?
2. **Real-time Updates**: Should we support WebSocket-based live updates in Phase 2?
3. **Embedding**: Should shared dashboards be embeddable via iframe?
4. **Mobile**: What's the minimum mobile experience for shared dashboards?
5. **Versioning**: Should we support dashboard version history?

---

## Appendix: File Structure

```
ui/src/
├── app/
│   └── bi/
│       └── shared/
│           └── [token]/
│               └── page.tsx      # Shared dashboard viewer
├── components/
│   └── bi/
│       ├── index.ts
│       ├── bi-tab.tsx            # Main BI module tab
│       ├── dashboard-list.tsx
│       ├── dashboard-card.tsx
│       ├── dashboard-editor.tsx
│       ├── dashboard-viewer.tsx
│       ├── dashboard-grid.tsx
│       ├── dashboard-header.tsx
│       ├── chart-widget.tsx
│       ├── chart-builder/
│       │   ├── index.ts
│       │   ├── chart-builder-dialog.tsx
│       │   ├── data-source-panel.tsx
│       │   ├── chart-type-selector.tsx
│       │   ├── chart-config-panel.tsx
│       │   └── chart-preview.tsx
│       ├── charts/
│       │   ├── index.ts
│       │   ├── bar-chart.tsx
│       │   ├── line-chart.tsx
│       │   ├── pie-chart.tsx
│       │   ├── kpi-card.tsx
│       │   ├── data-table.tsx
│       │   └── ...
│       ├── filters/
│       │   ├── global-filters-panel.tsx
│       │   └── filter-control.tsx
│       └── sharing/
│           ├── share-dialog.tsx
│           └── share-link-list.tsx
├── lib/
│   └── bi-api.ts                 # BI-specific API functions
└── types/
    └── bi.ts                     # BI type definitions

api/
├── routes/
│   └── bi.py                     # BI API endpoints
└── models/
    └── bi.py                     # Pydantic models for BI
```
