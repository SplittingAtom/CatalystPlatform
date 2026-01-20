# BI Module Specification

## Overview

The BI (Business Intelligence) module extends the Catalyst Data Platform with self-service analytics capabilities, enabling users to create, share, and consume interactive dashboards built on top of Iceberg tables.

> **Important**: This module requires basic authentication to be implemented before Phase 5 (Sharing). See [Authentication Strategy](#authentication-strategy) section for the interim approach.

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
- Real-time collaborative editing (last-write-wins for Phase 1)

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
| UC-9 | As a data analyst, I want to restore a previous version of my dashboard | Must Have |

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
│  │                    Supporting Infrastructure                         │   │
│  │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐     │   │
│  │  │  Chart Cache    │  │ Error Boundaries│  │  Theme Manager  │     │   │
│  │  │  (SWR)          │  │  (per chart)    │  │  (ECharts)      │     │   │
│  │  └─────────────────┘  └─────────────────┘  └─────────────────┘     │   │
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
│  │  Versioning     │  │  Batch execute  │  │  Track access   │             │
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
│  │  bi_dashboards │ bi_dashboard_versions │ bi_charts │ bi_share_links │   │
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
│   │   ├── chart-widget.tsx (Individual chart in grid)
│   │   └── chart-error-boundary.tsx (Error isolation per chart)
│   ├── chart-builder-dialog.tsx (Full-screen chart editor)
│   │   ├── data-source-panel.tsx (SQL or Visual mode)
│   │   │   ├── sql-editor.tsx (Reuse from Query module)
│   │   │   └── visual-builder.tsx (Reuse from Query module)
│   │   ├── chart-type-selector.tsx (Chart type grid)
│   │   ├── chart-config-panel.tsx (Axes, colors, labels)
│   │   └── chart-preview.tsx (Live preview)
│   ├── global-filters-panel.tsx (Dashboard-wide filters)
│   ├── version-history-dialog.tsx (View/restore versions)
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
│  [+ Add Chart]  [Global Filters ▾]  [Version History]                       │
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
│  │ GROUP BY region                  │  │  └─────────────────────────────┘ ││
│  │ ORDER BY SUM(revenue) DESC       │  │                                   ││
│  │                                   │  │  Rows: 8 | Columns: 2             ││
│  │ [▶ Run Query]                    │  └─────────────────────────────────┘│
│  └───────────────────────────────────┘                                      │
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

| Type | Use Case | Data Requirements | ECharts Type |
|------|----------|-------------------|--------------|
| **Bar** | Compare values across categories | 1 dimension, 1+ measures | `bar` |
| **Line** | Show trends over time | 1 time dimension, 1+ measures | `line` |
| **Area** | Show cumulative trends | 1 time dimension, 1+ measures | `line` + `areaStyle` |
| **Pie** | Show proportions | 1 dimension, 1 measure | `pie` |
| **Donut** | Show proportions with center stat | 1 dimension, 1 measure | `pie` + radius |
| **KPI Card** | Single metric display | 1 measure, optional comparison | Custom component |
| **Table** | Detailed data view | Any columns | Custom component |
| **Scatter** | Correlation analysis | 2 measures, optional dimension | `scatter` |
| **Gauge** | Progress toward goal | 1 measure, target value | `gauge` |
| **Treemap** | Hierarchical proportions | 1-2 dimensions, 1 measure | `treemap` |

### Phase 2 Chart Types

| Type | Use Case | Data Requirements | ECharts Type |
|------|----------|-------------------|--------------|
| **Heatmap** | Density visualization | 2 dimensions, 1 measure | `heatmap` |
| **Funnel** | Conversion analysis | 1 dimension, 1 measure | `funnel` |
| **Sankey** | Flow visualization | Source, target, value | `sankey` |
| **Candlestick** | Financial data | Open, high, low, close | `candlestick` |
| **Radar** | Multi-dimensional comparison | N dimensions, 1+ measures | `radar` |
| **Waterfall** | Cumulative effect | 1 dimension, 1 measure | `bar` + stacking |

---

## Data Model

### PostgreSQL Schema

```sql
-- Dashboard metadata
CREATE TABLE bi_dashboards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    owner_id VARCHAR(255), -- Session ID or user ID when auth is implemented
    thumbnail_url TEXT,
    layout JSONB NOT NULL DEFAULT '[]', -- react-grid-layout config
    global_filters JSONB DEFAULT '[]',
    settings JSONB DEFAULT '{}', -- auto_refresh_seconds, theme, etc.
    is_template BOOLEAN DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Dashboard version history (following config_history pattern)
CREATE TABLE bi_dashboard_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    layout JSONB NOT NULL,
    global_filters JSONB,
    settings JSONB,
    change_type VARCHAR(20) CHECK (change_type IN ('create', 'update', 'restore')),
    changed_by VARCHAR(255) DEFAULT 'anonymous',
    changed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    change_reason TEXT,
    UNIQUE (dashboard_id, version)
);

-- Chart definitions
CREATE TABLE bi_charts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    chart_type VARCHAR(50) NOT NULL,
    data_source JSONB NOT NULL, -- {type: "sql"|"visual", query: string, visual_config?: {...}}
    chart_config JSONB NOT NULL, -- {x_axis, y_axis, colors, legend, ...}
    query_hash VARCHAR(32) GENERATED ALWAYS AS (md5(data_source::text)) STORED,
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
    created_by VARCHAR(255) -- Session ID or user ID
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
CREATE INDEX idx_bi_charts_dashboard_created ON bi_charts(dashboard_id, created_at);
CREATE INDEX idx_bi_charts_query_hash ON bi_charts(query_hash);
CREATE INDEX idx_bi_share_links_token ON bi_share_links(token);
CREATE INDEX idx_bi_share_links_dashboard ON bi_share_links(dashboard_id);
CREATE INDEX idx_bi_share_links_active ON bi_share_links(dashboard_id)
    WHERE expires_at IS NULL OR expires_at > NOW();
CREATE INDEX idx_bi_dashboard_versions_dashboard ON bi_dashboard_versions(dashboard_id, version DESC);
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
  version: number;
  createdAt: string;
  updatedAt: string;
  charts?: Chart[]; // Populated when loading full dashboard
}

export interface DashboardSettings {
  autoRefreshSeconds?: number; // null = no auto-refresh
  theme?: 'light' | 'dark' | 'tokyo-night' | 'inherit';
  defaultTimeRange?: string; // 'last_7_days', 'last_30_days', etc.
  maxCharts?: number; // Default: 25
}

export interface DashboardVersion {
  id: string;
  dashboardId: string;
  version: number;
  name: string;
  description?: string;
  layout: GridLayout.Layout[];
  globalFilters: GlobalFilter[];
  settings: DashboardSettings;
  changeType: 'create' | 'update' | 'restore';
  changedBy: string;
  changedAt: string;
  changeReason?: string;
}

export interface Chart {
  id: string;
  dashboardId: string;
  name: string;
  chartType: ChartType;
  dataSource: DataSource;
  chartConfig: ChartConfig;
  queryHash: string;
  cachedData?: QueryResult;
  cachedAt?: string;
  createdAt: string;
  updatedAt: string;
}

export type ChartType =
  // Phase 1
  | 'bar' | 'line' | 'area' | 'pie' | 'donut'
  | 'kpi' | 'table' | 'scatter' | 'gauge' | 'treemap'
  // Phase 2
  | 'heatmap' | 'funnel' | 'sankey' | 'candlestick' | 'radar' | 'waterfall';

export type DataSource =
  | { type: 'sql'; query: string }
  | { type: 'visual'; query: string; visualConfig: VisualQueryState };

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
| POST | `/bi/charts/{id}/execute` | Execute chart query |
| POST | `/bi/charts/preview` | Preview chart (without saving) |
| POST | `/bi/dashboards/{id}/execute-all` | Execute all charts in parallel |

### Sharing Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/bi/dashboards/{id}/share` | Generate share link |
| GET | `/bi/shared/{token}` | Access shared dashboard |
| GET | `/bi/shared/{token}/validate` | Pre-validate share link |
| DELETE | `/bi/share-links/{id}` | Revoke share link |
| GET | `/bi/dashboards/{id}/share-links` | List share links for dashboard |

### Versioning Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/dashboards/{id}/versions` | List version history |
| GET | `/bi/dashboards/{id}/versions/{version}` | Get specific version |
| POST | `/bi/dashboards/{id}/versions/{version}/restore` | Restore to version |

### Template Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/templates` | List available templates |
| POST | `/bi/templates/{id}/create` | Create dashboard from template |

### Real-Time Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/dashboards/{id}/events` | SSE stream for dashboard updates |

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

## Authentication Strategy

### Current State

Catalyst does not currently have authentication implemented. The BI module requires user identity for:
- Dashboard ownership (`owner_id`)
- Share link creation tracking (`created_by`)
- "My Dashboards" vs "Shared with Me" filtering
- Permission enforcement

### Interim Approach (Phase 1-4)

Until authentication is implemented, the BI module will use an **anonymous mode** with browser session identification:

1. **Session ID Generation**: Generate a UUID stored in localStorage

```typescript
// ui/src/lib/bi-session.ts
export function getSessionId(): string {
  let sessionId = localStorage.getItem('bi_session_id');
  if (!sessionId) {
    sessionId = crypto.randomUUID();
    localStorage.setItem('bi_session_id', sessionId);
  }
  return sessionId;
}
```

2. **Owner ID Handling**: Use session ID as `owner_id` placeholder
   - Stored as `anon:{session_id}` to distinguish from future real user IDs
   - Example: `anon:550e8400-e29b-41d4-a716-446655440000`

3. **Dashboard Filtering**:
   - "My Dashboards" = dashboards where `owner_id` matches current session
   - "All Dashboards" = all dashboards (no authentication = public access)
   - "Shared with Me" = disabled until Phase 5

4. **Limitations**:
   - Users lose "ownership" when clearing browser storage
   - No cross-device ownership continuity
   - All dashboards are effectively public

### Phase 5 Requirements

Before implementing sharing features, the following must be complete:

- [ ] Basic session-based authentication (username/password or OAuth)
- [ ] User table with unique identifiers
- [ ] Migration script to convert `anon:*` owner IDs to real user IDs
- [ ] API middleware to extract and validate user identity

### Migration Path

When authentication is implemented:

1. **Database Migration**:

```sql
-- Add user_id foreign key to bi_dashboards
ALTER TABLE bi_dashboards ADD COLUMN user_id UUID REFERENCES users(id);

-- Migrate anonymous sessions that can be claimed
-- (Users provide session ID during first authenticated login)
UPDATE bi_dashboards
SET user_id = :claimed_user_id
WHERE owner_id = 'anon:' || :session_id;
```

2. **API Update**: Replace session ID with authenticated user ID

3. **Feature Unlock**: Enable "Shared with Me" filtering and creator tracking

---

## Security Considerations

### Share Link Security

1. **Token Generation**: Use `crypto.randomBytes(32).toString('hex')` for 64-char tokens
2. **Token Storage**: Store hashed tokens, compare with timing-safe equality
3. **Expiration**: Default 7-day expiry, configurable up to 90 days
4. **Password Protection**: Optional bcrypt-hashed password
5. **Rate Limiting**: 100 requests/minute per token

### Query Security

1. **SQL Injection Prevention**:
   - Global filters applied via parameterized queries only
   - Column names validated against actual table schema before use
   - DuckDB query sandboxing for user-provided SQL
2. **Resource Limits**: Query timeout (15s default for charts), result size limits (100k rows)
3. **Table Access**: Future integration with row-level security

### SSE/WebSocket Security

1. **Connection Rate**: 10 connections/minute per IP
2. **Message Rate**: 60 messages/minute per connection
3. **Heartbeat Timeout**: 30 seconds

### Data Security

1. **No PII in URLs**: Dashboard IDs, not names, in URLs
2. **Audit Logging**: Log all share link creations and accesses
3. **Cache Invalidation**: Clear cached data when source tables change

---

## Implementation Phases

### Phase 1: Foundation (Week 1-2)

**Backend:**
- Database migrations for bi_* tables (including bi_dashboard_versions)
- Dashboard CRUD endpoints with version tracking
- Chart CRUD endpoints
- Basic query execution integration

**Frontend:**
- BI tab in workload bar
- Dashboard list view
- Create/edit dashboard dialog
- Basic dashboard grid (static layout)
- Chart error boundaries (React Error Boundary)
- SWR caching setup for chart data
- Anonymous session management

**Decisions Implemented:**
- Max charts per dashboard: **25**
- Query timeout for charts: **15 seconds**

### Phase 2: Chart Builder (Week 3-4.5)

**Backend:**
- Chart preview endpoint
- Batch chart execution endpoint

**Frontend:**
- Chart builder dialog
- SQL data source integration
- Visual data source integration
- Chart type selector
- Chart configuration panel
- Optimistic updates for form interactions

### Phase 3: Visualizations (Week 4.5-5.5)

**Frontend:**
- Integrate Apache ECharts with tree-shaking
- Create ChartRenderer wrapper component
- Implement option builders for Phase 1 charts:
  - Bar, Line, Area, Pie, Donut, Scatter, Gauge, Treemap
- Register Tokyo Night and dark ECharts themes
- Implement KPI Card (custom component)
- Implement Data Table (using @tanstack/react-table)
- Add chart interactivity (tooltips, zoom, data zoom)
- Loading skeletons for all chart types

### Phase 4: Dashboard Features (Week 5.5-7)

**Backend:**
- SSE endpoint for push-based updates (`/bi/dashboards/{id}/events`)
- Global filter application with parameterized queries

**Frontend:**
- Drag-and-drop grid layout (react-grid-layout)
- Auto-refresh controls with SSE
- Tab visibility detection (pause updates when hidden)
- Global filters panel
- Dashboard settings dialog
- Export to CSV
- Optimistic updates for drag/resize operations
- Version history dialog

### Phase 5: Sharing (Week 7-8.5)

> **Prerequisite**: Basic authentication must be implemented before this phase.

**Backend:**
- Share link generation
- Token validation and pre-validation endpoints
- Access tracking

**Frontend:**
- Share dashboard dialog
- Read-only dashboard viewer
- Password protection UI

### Phase 6: Polish & Templates (Week 8.5-9.5)

**Backend:**
- Template CRUD
- Performance optimization

**Frontend:**
- Template gallery (3-5 manual templates)
- Dashboard duplication
- Static placeholder thumbnails (real thumbnails deferred)
- Loading state skeletons
- Accessibility improvements

---

## Technical Decisions

### Charting Library: Apache ECharts

**Decision**: Use Apache ECharts as the single charting library for all chart types.

**Rationale:**

| Factor | ECharts | Alternative (Recharts + Nivo) |
|--------|---------|-------------------------------|
| Chart type coverage | 16/16 native | 6/16 + 12/16 (two libraries) |
| Library switching | None required | Required at Phase 2 |
| Bundle size (tree-shaken) | ~120KB initial | ~45KB + ~150KB lazy |
| Large dataset performance | Canvas, 100K+ points | SVG, ~10K limit |
| Enterprise adoption | Alibaba, Apache Foundation | Various |

**Benefits:**
1. **Single Library**: All Phase 1 and Phase 2 chart types natively supported
2. **Canvas Rendering**: Superior performance for large datasets
3. **No Migration Risk**: Eliminates Phase 2 library transition
4. **Enterprise-Grade**: Apache Software Foundation project, 47K+ GitHub stars

**Trade-offs:**
1. **Larger Initial Bundle**: Mitigated by tree-shaking (~120KB) and lazy loading
2. **Option-Based API**: Different paradigm from JSX components, but consistent

**Alternatives Considered:**

| Library | Verdict |
|---------|---------|
| Recharts | Rejected: Missing 6 chart types for Phase 2 |
| Nivo | Rejected: Would require two libraries |
| Chart.js | Rejected: Less customizable, fewer chart types |
| Highcharts | Rejected: Commercial license required |
| D3.js | Rejected: Too low-level |

### Bundle Size Strategy

**Tree-Shaking Configuration:**

```typescript
// ui/src/lib/echarts/index.ts
import * as echarts from 'echarts/core';
import { BarChart, LineChart, PieChart, GaugeChart, ScatterChart, TreemapChart } from 'echarts/charts';
import { TitleComponent, TooltipComponent, LegendComponent, GridComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  BarChart, LineChart, PieChart, GaugeChart, ScatterChart, TreemapChart,
  TitleComponent, TooltipComponent, LegendComponent, GridComponent,
  CanvasRenderer
]);

export { echarts };
```

**Lazy Loading for Phase 2 Charts:**

```typescript
// ui/src/components/bi/charts/lazy-charts.ts
import dynamic from 'next/dynamic';

export const HeatmapChartWidget = dynamic(
  () => import('./heatmap-chart'),
  { loading: () => <ChartSkeleton />, ssr: false }
);
```

**Expected Bundle Sizes:**

| Configuration | Size (gzipped) |
|---------------|----------------|
| Phase 1 charts (tree-shaken) | ~120KB |
| Phase 1 + Phase 2 (tree-shaken) | ~180KB |
| With lazy loading (initial) | ~80KB + lazy chunks |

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
- Matches pattern in Visual Query Builder

### Caching Strategy

**Phase 1:** Client-side caching with SWR

```typescript
// ui/src/lib/bi-cache.ts
import useSWR from 'swr';

const CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutes

export function useCachedChartData(chartId: string, query: string) {
  return useSWR(
    ['chart-data', chartId, query],
    () => executeChartQuery(chartId),
    {
      revalidateOnFocus: false,
      dedupingInterval: 60000,
      errorRetryCount: 2,
    }
  );
}
```

**Phase 2:** Add server-side caching (Redis or in-memory with query hash keys)

**Phase 3:** Cache invalidation on table changes via catalog event hooks

### Auto-Refresh Strategy

**Approach:** Server-Sent Events (SSE)

**Rationale:**
- Simpler than WebSocket for unidirectional updates
- Better browser support and automatic reconnection
- Works through proxies without special configuration

**Implementation:**

```python
# api/routes/bi.py
@router.get("/bi/dashboards/{id}/events")
async def dashboard_events(id: str):
    async def event_generator():
        while True:
            updated_charts = await check_chart_updates(id)
            if updated_charts:
                yield f"data: {json.dumps(updated_charts)}\n\n"
            await asyncio.sleep(30)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
```

**Client-side with tab visibility:**

```typescript
useEffect(() => {
  if (document.hidden || !autoRefreshEnabled) return;

  const eventSource = new EventSource(`/bi/dashboards/${id}/events`);
  eventSource.onmessage = (event) => {
    const updates = JSON.parse(event.data);
    updates.forEach(chartId => mutate(['chart-data', chartId]));
  };

  return () => eventSource.close();
}, [id, autoRefreshEnabled]);
```

---

## Risk Assessment

| Risk | Likelihood | Impact | Mitigation | Status |
|------|------------|--------|------------|--------|
| Authentication blocks sharing | High | High | Interim anonymous mode; auth tracked separately | Mitigated |
| No caching causes poor performance | High | High | SWR caching from Phase 1 | Resolved |
| ECharts learning curve | Medium | Low | Comprehensive docs, consistent API | Accepted |
| Slow queries blocking dashboard load | High | High | 15s timeout, parallel execution, caching | Mitigated |
| Grid layout performance with many charts | Low | Medium | Max 25 charts limit, lazy loading | Mitigated |
| Share link token brute force | Low | High | Rate limiting, 64-char tokens, monitoring | Mitigated |
| Stale cached data | Medium | Medium | Cache invalidation on table changes, show cache age | Mitigated |
| Global filters SQL injection | Medium | High | Parameterized queries, column validation | Resolved |
| Single chart failure crashes dashboard | Medium | High | React Error Boundaries per chart | Resolved |
| SSE connection limits | Low | Medium | Tab visibility detection, connection pooling | Mitigated |

---

## Resolved Questions

| Question | Decision | Rationale |
|----------|----------|-----------|
| How should dashboard ownership work before auth? | Anonymous session mode with localStorage | Allows development to proceed; migration path documented |
| Should we support WebSocket-based live updates? | Yes, via SSE in Phase 4 | More efficient than polling for concurrent users |
| Should shared dashboards be embeddable via iframe? | Deferred to post-Phase 6 | Out of scope for initial release |
| What's the minimum mobile experience? | Responsive read-only view | Dashboard editing remains desktop-only |
| Should we support dashboard version history? | Yes, from Phase 1 | Following config_history pattern |
| What is the maximum chart query timeout? | 15 seconds for charts, 30 seconds for exports | Balances UX with resource usage |
| Should there be a limit on charts per dashboard? | Max 25 charts | Prevents performance issues |
| Is PostgreSQL mandatory for BI module? | Yes | JSONB support required for configuration storage |
| Which charting library? | Apache ECharts | Single library for all chart types, Canvas performance |

---

## Success Metrics

| Metric | Target |
|--------|--------|
| Dashboard creation time | < 5 minutes for simple dashboard |
| Chart render time | < 500ms for cached data |
| Share link creation | < 2 seconds |
| Concurrent dashboards | 100+ without degradation |
| User adoption | 50% of active users within 3 months |
| Cache hit rate | > 80% for dashboard loads |
| Error boundary activations | < 1% of chart renders |

---

## Pre-Implementation Checklist

Complete before starting Phase 1:

- [ ] **Authentication timeline confirmed** (1 day)
  - Document expected auth implementation date
  - Confirm interim anonymous mode is acceptable

- [ ] **react-grid-layout proof-of-concept** (2 days)
  - Create minimal dashboard grid demo
  - Verify drag/resize performance
  - Test serialization/deserialization of layout

- [ ] **Apache ECharts evaluation** (1 day)
  - Create sample charts for each Phase 1 type
  - Verify tree-shaking configuration works
  - Test Tokyo Night theme integration

- [ ] **PostgreSQL BI schema setup** (0.5 days)
  - Create migration script for bi_* tables
  - Verify JSONB operations work as expected
  - Test cascade deletes

- [ ] **Caching infrastructure** (0.5 days)
  - Install and configure SWR
  - Create bi-cache.ts with test queries
  - Verify cache invalidation works

**Total Pre-Implementation Time:** 5 days

---

## Frontend Dependencies

Add to `ui/package.json`:

```json
{
  "dependencies": {
    "echarts": "^5.5.1",
    "react-grid-layout": "^1.4.4",
    "react-error-boundary": "^4.0.13",
    "swr": "^2.2.5"
  },
  "devDependencies": {
    "@types/react-grid-layout": "^1.3.5"
  }
}
```

| Package | Version | Size (gzipped) | Purpose |
|---------|---------|----------------|---------|
| `echarts` | ^5.5.1 | ~120KB (tree-shaken) | Chart visualizations |
| `react-grid-layout` | ^1.4.4 | ~15KB | Dashboard drag-and-drop |
| `react-error-boundary` | ^4.0.13 | ~2KB | Chart error isolation |
| `swr` | ^2.2.5 | ~12KB | Data fetching with caching |

---

## Appendix: File Structure

```
ui/src/
├── app/
│   └── bi/
│       └── shared/
│           └── [token]/
│               └── page.tsx              # Shared dashboard viewer
├── components/
│   └── bi/
│       ├── index.ts
│       ├── bi-tab.tsx                    # Main BI module tab
│       ├── dashboard-list.tsx
│       ├── dashboard-card.tsx
│       ├── dashboard-editor.tsx
│       ├── dashboard-viewer.tsx
│       ├── dashboard-grid.tsx
│       ├── dashboard-header.tsx
│       ├── chart-widget.tsx
│       ├── chart-error-boundary.tsx      # Error boundary wrapper
│       ├── chart-skeleton.tsx            # Loading state skeleton
│       ├── version-history-dialog.tsx    # Version history viewer
│       ├── chart-builder/
│       │   ├── index.ts
│       │   ├── chart-builder-dialog.tsx
│       │   ├── data-source-panel.tsx
│       │   ├── chart-type-selector.tsx
│       │   ├── chart-config-panel.tsx
│       │   └── chart-preview.tsx
│       ├── charts/
│       │   ├── index.ts
│       │   ├── chart-renderer.tsx        # ECharts wrapper
│       │   ├── option-builders/
│       │   │   ├── index.ts              # Central registry
│       │   │   ├── bar-option.ts
│       │   │   ├── line-option.ts
│       │   │   ├── area-option.ts
│       │   │   ├── pie-option.ts
│       │   │   ├── donut-option.ts
│       │   │   ├── scatter-option.ts
│       │   │   ├── gauge-option.ts
│       │   │   ├── treemap-option.ts
│       │   │   └── theme-colors.ts
│       │   ├── kpi-card.tsx              # Custom KPI component
│       │   ├── data-table-chart.tsx      # Custom table component
│       │   └── lazy/                     # Phase 2 lazy-loaded charts
│       │       ├── heatmap-chart.tsx
│       │       ├── funnel-chart.tsx
│       │       ├── sankey-chart.tsx
│       │       ├── candlestick-chart.tsx
│       │       ├── radar-chart.tsx
│       │       └── waterfall-chart.tsx
│       ├── filters/
│       │   ├── global-filters-panel.tsx
│       │   └── filter-control.tsx
│       └── sharing/
│           ├── share-dialog.tsx
│           └── share-link-list.tsx
├── lib/
│   ├── bi-api.ts                         # BI-specific API functions
│   ├── bi-cache.ts                       # SWR caching utilities
│   ├── bi-session.ts                     # Anonymous session management
│   └── echarts/
│       ├── index.ts                      # Tree-shaken ECharts setup
│       └── themes.ts                     # Tokyo Night + dark themes
└── types/
    └── bi.ts                             # BI type definitions

api/
├── routes/
│   └── bi.py                             # BI API endpoints + SSE
└── models/
    └── bi.py                             # Pydantic models for BI
```

---

## Appendix: ECharts Theme Configuration

```typescript
// ui/src/lib/echarts/themes.ts
import * as echarts from 'echarts/core';

export const tokyoNightTheme = {
  color: [
    '#7aa2f7', // blue (primary)
    '#9ece6a', // green
    '#bb9af7', // purple
    '#7dcfff', // cyan
    '#ff9e64', // orange
    '#f7768e', // red/pink
    '#e0af68', // yellow
    '#73daca', // teal
  ],
  backgroundColor: '#1a1b26',
  textStyle: { color: '#a9b1d6' },
  title: { textStyle: { color: '#c0caf5' } },
  legend: { textStyle: { color: '#a9b1d6' } },
  tooltip: {
    backgroundColor: '#24283b',
    borderColor: '#414868',
    textStyle: { color: '#c0caf5' },
  },
  categoryAxis: {
    axisLine: { lineStyle: { color: '#414868' } },
    splitLine: { lineStyle: { color: '#292e42' } },
    axisLabel: { color: '#a9b1d6' },
  },
  valueAxis: {
    axisLine: { lineStyle: { color: '#414868' } },
    splitLine: { lineStyle: { color: '#292e42' } },
    axisLabel: { color: '#a9b1d6' },
  },
};

echarts.registerTheme('tokyo-night', tokyoNightTheme);
```

---

## Appendix: ChartRenderer Component

```typescript
// ui/src/components/bi/charts/chart-renderer.tsx
'use client';

import { useEffect, useRef } from 'react';
import { echarts } from '@/lib/echarts';
import type { EChartsOption, ECharts } from 'echarts';
import { useTheme } from 'next-themes';

interface ChartRendererProps {
  option: EChartsOption;
  className?: string;
  loading?: boolean;
  onChartReady?: (chart: ECharts) => void;
  onEvents?: Record<string, (params: unknown) => void>;
}

export function ChartRenderer({
  option,
  className = 'w-full h-full',
  loading = false,
  onChartReady,
  onEvents,
}: ChartRendererProps) {
  const chartRef = useRef<HTMLDivElement>(null);
  const chartInstance = useRef<ECharts | null>(null);
  const { resolvedTheme } = useTheme();

  useEffect(() => {
    if (!chartRef.current) return;

    const echartsTheme = resolvedTheme === 'tokyo-night'
      ? 'tokyo-night'
      : resolvedTheme === 'dark' ? 'dark' : undefined;

    chartInstance.current = echarts.init(chartRef.current, echartsTheme, {
      renderer: 'canvas',
      useDirtyRect: true,
    });

    onChartReady?.(chartInstance.current);

    const resizeObserver = new ResizeObserver(() => {
      chartInstance.current?.resize();
    });
    resizeObserver.observe(chartRef.current);

    return () => {
      resizeObserver.disconnect();
      chartInstance.current?.dispose();
    };
  }, [resolvedTheme, onChartReady]);

  useEffect(() => {
    chartInstance.current?.setOption(option);
  }, [option]);

  useEffect(() => {
    if (loading) {
      chartInstance.current?.showLoading();
    } else {
      chartInstance.current?.hideLoading();
    }
  }, [loading]);

  useEffect(() => {
    if (!chartInstance.current || !onEvents) return;
    Object.entries(onEvents).forEach(([event, handler]) => {
      chartInstance.current?.on(event, handler);
    });
    return () => {
      Object.keys(onEvents).forEach((event) => {
        chartInstance.current?.off(event);
      });
    };
  }, [onEvents]);

  return <div ref={chartRef} className={className} />;
}
```

---

*Specification Version: 2.0*
*Last Updated: 2026-01-19*
*Status: Approved with Conditions (pending authentication timeline)*
