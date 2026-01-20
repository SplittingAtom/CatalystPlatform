# Catalyst Data Platform

A self-service data platform for managing Apache Iceberg tables on S3-compatible storage.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│         Next.js 15 + React 19 + shadcn/ui + Tailwind           │
│                    http://192.168.1.18:3000                     │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (API)                            │
│            FastAPI + PyIceberg + DuckDB + Polars               │
│                    http://192.168.1.18:8000                     │
│                      /metrics (Prometheus)                      │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ Catalog DB    │     │ MinIO S3      │     │ Monitoring    │
│ SQLite or     │     │ 192.168.1.5   │     │ Prometheus    │
│ PostgreSQL    │     │               │     │ Grafana       │
└───────────────┘     └───────────────┘     └───────────────┘
```

**Note**: Authentication is controlled by the `auth_enabled` feature flag in the database. When disabled (default), all endpoints are public with anonymous access. Enable via `/config/v2/flags/auth_enabled/toggle` API or directly in PostgreSQL. See [Authentication](#authentication) section for details.

## Data Model

The platform uses a hierarchical namespace structure aligned with SQL conventions:

```
Database → Schema → Table → Fields
```

- **Database**: Top-level logical grouping (e.g., `sales`, `baseball`, `analytics`)
- **Schema**: Namespace within a database, typically with quality tier:
  - `bronze` - Raw, unprocessed data
  - `silver` - Cleaned, validated data
  - `gold` - Aggregated, business-ready data
- **Table**: Iceberg table containing data
- **Fields**: Columns with types (string, long, double, boolean, timestamp, date)

**Naming Convention**: All names must be lowercase, start with a letter, and contain only letters, numbers, and underscores.

**Table Identifier Format**: `database.schema.table` (e.g., `baseball.bronze.batting`)

This format is used consistently across Iceberg and DuckDB SQL queries.

## Project Structure

```
/home/ansible/projects/catalyst/
├── api/
│   ├── __init__.py
│   ├── main.py              # FastAPI application entry point
│   ├── middleware/
│   │   ├── __init__.py
│   │   ├── auth.py          # JWT/API key authentication middleware
│   │   ├── metrics.py       # Prometheus metrics middleware
│   │   └── permissions.py   # Permission checking middleware
│   ├── notebook/            # Jupyter notebook kernel management
│   │   ├── __init__.py
│   │   ├── kernel_manager.py  # Jupyter kernel lifecycle
│   │   └── file_manager.py    # Notebook file operations
│   └── routes/
│       ├── __init__.py
│       ├── health.py        # Health/info endpoints
│       ├── metrics.py       # Prometheus metrics endpoints
│       ├── namespaces.py    # Namespace endpoints
│       ├── tables.py        # Table endpoints
│       ├── ingestion.py     # Ingestion endpoints
│       ├── query.py         # Query endpoints
│       ├── data.py          # Data exploration endpoints
│       ├── polars.py        # Polars wrangling endpoints
│       ├── config.py        # Configuration management endpoints (legacy)
│       ├── config_v2.py     # Configuration v2 with feature flags
│       ├── auth.py          # Authentication proxy endpoints
│       ├── users.py         # User management endpoints
│       ├── roles.py         # Role management endpoints
│       ├── groups.py        # Group management endpoints
│       ├── service_accounts.py  # Service account/API key endpoints
│       ├── bi.py            # BI dashboard and chart endpoints
│       ├── notebook.py      # Jupyter notebook endpoints
│       └── gists.py         # Code snippets endpoints
├── config/
│   ├── __init__.py
│   └── settings.py          # S3 and catalog configuration (loads from .env)
├── core/
│   ├── __init__.py
│   ├── catalog.py           # Iceberg catalog management
│   ├── ingestion.py         # Data ingestion utilities
│   ├── query.py             # Query execution (DuckDB)
│   ├── metrics.py           # Prometheus metrics registry
│   ├── bi_repository.py     # BI dashboard/chart data access
│   ├── auth_repository.py   # User/role/group data access
│   ├── supabase_client.py   # Supabase GoTrue client
│   ├── permissions.py       # Permission constants and helpers
│   ├── api_keys.py          # API key generation and validation
│   ├── config_repository.py # Configuration v2 database access
│   ├── gists_repository.py  # Code snippets data access
│   └── polars_wrangling/    # Polars-based wrangling module
│       ├── __init__.py      # Module exports
│       ├── session.py       # Session manager with undo/redo, TTL cleanup
│       ├── executor.py      # Polars operation executor (50+ operations)
│       └── codegen.py       # Python code generator
├── models/
│   ├── __init__.py
│   ├── domain.py            # Domain, Database, Table, Field models
│   ├── wrangling.py         # Pydantic models for wrangling operations
│   ├── config.py            # Configuration v2 models
│   ├── auth.py              # User, Role, Group, Permission models
│   ├── bi.py                # BI dashboard, chart, template models
│   ├── notebook.py          # Notebook, cell, kernel models
│   └── gists.py             # Code snippet models
├── tests/
│   ├── __init__.py
│   ├── conftest.py          # Pytest fixtures
│   ├── unit/
│   └── integration/
├── ui/                      # Next.js frontend
│   ├── src/
│   │   ├── app/
│   │   │   ├── layout.tsx          # Root layout with providers
│   │   │   ├── page.tsx            # Main dashboard with tabs
│   │   │   ├── globals.css         # Global styles
│   │   │   ├── login/
│   │   │   │   └── page.tsx        # Authentication login page
│   │   │   ├── configurations/
│   │   │   │   └── page.tsx        # System configuration page
│   │   │   ├── user-management/
│   │   │   │   └── page.tsx        # User management page
│   │   │   ├── gists/
│   │   │   │   └── page.tsx        # Code snippets page
│   │   │   └── settings/
│   │   │       └── page.tsx        # Personal settings page
│   │   ├── components/
│   │   │   ├── app-menu.tsx        # Application navigation dropdown
│   │   │   ├── auth/               # Authentication components
│   │   │   │   ├── auth-provider.tsx   # AuthContext and useAuth hook
│   │   │   │   └── permission-gate.tsx # Conditional rendering by permission
│   │   │   ├── catalog/            # Catalog browser components
│   │   │   │   └── catalog-tab.tsx
│   │   │   ├── ingestion/          # Data ingestion components
│   │   │   │   ├── ingestion-tab.tsx
│   │   │   │   └── bulk-upload.tsx
│   │   │   ├── wrangling/          # Data transformation components
│   │   │   │   └── wrangling-tab.tsx
│   │   │   ├── query/              # Query builder components
│   │   │   │   ├── query-tab.tsx        # Main query tab with SQL/Visual modes
│   │   │   │   ├── types.ts             # TypeScript interfaces for query builder
│   │   │   │   ├── table-tree.tsx       # Hierarchical table browser (draggable)
│   │   │   │   ├── sql-editor.tsx       # SQL editor component
│   │   │   │   ├── tokyo-night-theme.ts # CodeMirror Tokyo Night theme
│   │   │   │   ├── results-panel.tsx    # Query results display with export
│   │   │   │   ├── query-history.tsx    # Query history panel (localStorage)
│   │   │   │   ├── saved-queries.tsx    # Saved queries panel
│   │   │   │   ├── save-query-dialog.tsx # Dialog for saving queries
│   │   │   │   └── visual-builder/      # Visual query builder module
│   │   │   │       ├── index.ts         # Module exports
│   │   │   │       ├── visual-builder.tsx   # Main visual builder container
│   │   │   │       ├── table-card.tsx       # Draggable table card with columns
│   │   │   │       ├── join-line.tsx        # SVG join visualization with boxes
│   │   │   │       ├── join-dialog.tsx      # Join configuration dialog
│   │   │   │       ├── join-detection.ts    # Auto-join suggestion algorithm
│   │   │   │       ├── sql-generator.ts     # Generates SQL from visual state
│   │   │   │       ├── canvas-toolbar.tsx   # Zoom and layout controls
│   │   │   │       ├── field-selection.tsx  # Selected columns summary panel
│   │   │   │       ├── filter-builder.tsx   # WHERE clause builder
│   │   │   │       ├── sort-builder.tsx     # ORDER BY builder
│   │   │   │       └── aggregation-builder.tsx # GROUP BY and aggregates
│   │   │   ├── bi/                 # BI dashboard components
│   │   │   │   ├── bi-tab.tsx           # Main BI tab with list/edit views
│   │   │   │   ├── dashboard-list.tsx   # Dashboard gallery grid
│   │   │   │   ├── dashboard-card.tsx   # Dashboard card with actions
│   │   │   │   ├── dashboard-editor.tsx # Dashboard editor view
│   │   │   │   ├── dashboard-grid.tsx   # CSS grid layout for charts
│   │   │   │   ├── create-dashboard-dialog.tsx
│   │   │   │   ├── chart-builder/       # Chart creation components
│   │   │   │   │   └── chart-builder-dialog.tsx
│   │   │   │   ├── charts/              # Chart rendering components
│   │   │   │   │   ├── chart-renderer.tsx    # ECharts wrapper
│   │   │   │   │   ├── chart-widget.tsx      # Chart container with actions
│   │   │   │   │   └── option-builders/      # Chart option builders
│   │   │   │   └── filters/             # Global filter components
│   │   │   │       └── global-filters-panel.tsx
│   │   │   ├── notebook/           # Jupyter notebook components
│   │   │   │   ├── notebook-tab.tsx     # Main notebook interface
│   │   │   │   ├── notebook-editor.tsx  # Notebook cell editor
│   │   │   │   ├── notebook-sidebar.tsx # File browser sidebar
│   │   │   │   ├── code-cell.tsx        # Code cell component
│   │   │   │   ├── markdown-cell.tsx    # Markdown cell component
│   │   │   │   ├── cell-output.tsx      # Cell execution output
│   │   │   │   └── kernel-status.tsx    # Kernel connection status
│   │   │   ├── gists/              # Code snippet components
│   │   │   │   ├── gist-sidebar.tsx     # Snippet list sidebar
│   │   │   │   ├── gist-code-editor.tsx # Code editor with syntax highlighting
│   │   │   │   └── gist-tags-input.tsx  # Tag management input
│   │   │   ├── logs/               # Log viewer components
│   │   │   │   └── logs-tab.tsx
│   │   │   ├── theme-provider.tsx
│   │   │   ├── theme-toggle.tsx
│   │   │   └── ui/                 # shadcn/ui components
│   │   ├── lib/
│   │   │   ├── api.ts       # Typed API client with auth token support
│   │   │   ├── utils.ts     # Utility functions
│   │   │   ├── bi-api.ts    # BI module API client
│   │   │   ├── bi-session.ts # Anonymous session management
│   │   │   ├── notebook-api.ts # Notebook API client
│   │   │   ├── gists-api.ts # Gists API client
│   │   │   ├── supabase/
│   │   │   │   └── client.ts # Supabase client singleton
│   │   │   └── echarts/     # ECharts configuration
│   │   │       ├── index.ts # Tree-shaken ECharts setup
│   │   │       └── themes.ts # Light/Dark/Tokyo Night themes
│   │   └── types/
│   │       ├── index.ts     # TypeScript types
│   │       ├── auth.ts      # Auth and permission types
│   │       └── bi.ts        # BI module types
│   ├── .env.local           # UI environment variables
│   └── package.json
├── docker/                  # Docker infrastructure
│   ├── prometheus/
│   │   └── prometheus.yml   # Prometheus scrape config
│   ├── grafana/
│   │   └── provisioning/    # Grafana datasources and dashboards
│   ├── postgres/
│   │   └── init/            # PostgreSQL init scripts
│   │       ├── 01-init-catalog.sql  # Iceberg catalog tables
│   │       ├── 02-config-schema.sql
│   │       ├── 03-bi-schema.sql     # BI dashboards, charts, templates
│   │       ├── 04-auth-schema.sql   # Users, roles, groups, permissions
│   │       └── 05-gists-schema.sql  # Code snippets module
│   ├── supabase/
│   │   └── init/            # Supabase GoTrue init scripts
│   │       └── 00-create-auth-schema.sql
│   ├── notebook/
│   │   ├── Dockerfile       # Jupyter kernel container
│   │   └── requirements.txt # Python dependencies
│   ├── scripts/
│   │   ├── migrate-sqlite-to-postgres.py
│   │   ├── verify-migration.py
│   │   └── create-admin-user.sh  # Create initial admin user
│   └── README.md            # Infrastructure documentation
├── docker-compose.yml       # Container orchestration (project root)
├── .env                     # API environment variables (secrets - not in git)
├── .env.example             # Template for .env file
├── .gitignore               # Git ignore rules
├── requirements.txt
├── pyproject.toml
├── catalog.db               # SQLite Iceberg catalog (when using sqlite backend)
└── CLAUDE.md                # This file
```

## Infrastructure (Docker)

The platform includes containerized infrastructure for monitoring and an optional PostgreSQL catalog backend.

### Quick Start

```bash
cd /home/ansible/projects/catalyst
docker compose up -d
```

### Services

| Service | Container | Port | Purpose |
|---------|-----------|------|---------|
| PostgreSQL | catalyst-postgres | 5432 | Iceberg catalog database |
| Supabase DB | catalyst-supabase-db | 5433 | Auth database (GoTrue) |
| Supabase Auth | catalyst-supabase-auth | 9999 | Authentication server (GoTrue) |
| Prometheus | catalyst-prometheus | 9090 | Metrics collection |
| Node Exporter | catalyst-node-exporter | 9100 | Hardware/OS metrics |
| Grafana | catalyst-grafana | 3001 | Metrics visualization |

### Access Points

- **Prometheus**: http://192.168.1.18:9090
- **Grafana**: http://192.168.1.18:3001 (admin/admin)
- **Supabase Auth**: http://192.168.1.18:9999
- **PostgreSQL**: localhost:5432 (catalyst/catalyst_secret)
- **Supabase DB**: localhost:5433 (supabase/supabase_secret)

### Application Metrics

The API server exposes Prometheus metrics at `/metrics`:

| Metric | Type | Description |
|--------|------|-------------|
| `catalyst_http_requests_total` | Counter | HTTP request counts by method, endpoint, status |
| `catalyst_http_request_duration_seconds` | Histogram | Request latency by method, endpoint |
| `catalyst_catalog_tables_total` | Gauge | Number of tables in catalog |
| `catalyst_query_executions_total` | Counter | SQL query executions by status |
| `catalyst_ingestions_total` | Counter | Ingestion operations by source type, status |

### Node Exporter Metrics

Hardware and OS metrics available:
- CPU usage: `node_cpu_seconds_total`
- Memory: `node_memory_MemAvailable_bytes`
- Disk: `node_filesystem_avail_bytes`
- Network: `node_network_receive_bytes_total`

### PostgreSQL Catalog Backend

The Iceberg catalog can use either SQLite (default) or PostgreSQL:

**SQLite (default)**:
```bash
CATALOG_DB_BACKEND=sqlite
CATALOG_DB_PATH=/home/ansible/projects/catalyst/catalog.db
```

**PostgreSQL**:
```bash
CATALOG_DB_BACKEND=postgresql
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=catalyst_secret
```

### Migrating from SQLite to PostgreSQL

1. Start PostgreSQL container:
   ```bash
   docker compose up -d postgres
   ```

2. Run migration script:
   ```bash
   python docker/scripts/migrate-sqlite-to-postgres.py \
       --sqlite-path ./catalog.db \
       --pg-host localhost \
       --pg-password catalyst_secret
   ```

3. Verify migration:
   ```bash
   python docker/scripts/verify-migration.py \
       --sqlite-path ./catalog.db \
       --pg-host localhost \
       --pg-password catalyst_secret
   ```

4. Update `.env` to use PostgreSQL:
   ```bash
   CATALOG_DB_BACKEND=postgresql
   ```

5. Restart API server

## Running the Platform

### 1. Start the API Server
```bash
cd /home/ansible/projects/catalyst
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 2 > /tmp/api.log 2>&1 &
```

**Notes**:
- `POLARS_RTCOMPAT=1` is required for CPU compatibility on some systems.
- `--workers 2` is required for notebook functionality. The Jupyter kernel's helper functions (`query_sql`, `load_table`, etc.) make HTTP calls back to the API, which requires multiple workers to avoid deadlock.

### 2. Start the UI Development Server
```bash
cd /home/ansible/projects/catalyst/ui
npm run dev > /tmp/ui.log 2>&1 &
```

### Access Points
- **UI**: http://192.168.1.18:3000
- **API**: http://192.168.1.18:8000
- **API Docs**: http://192.168.1.18:8000/docs

## UI Features

### Header Bar

The application header contains all navigation and status elements in a single line:

```
┌───────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ BI │ Notebook │    │ Logs │ Scheduler │ ● API │ ☀ │
│        └────────────────────────────────────────────────────────┘    └───────────────────┘ └─────┘└───┘
│                          Workload Bar                                     System Bar       Status Theme
└───────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

- **App Menu** (Atom icon): Navigation dropdown to Dashboard, Configurations, User Management, Gists, Settings
- **Workload Bar**: Catalog, Ingestion, Wrangling, Query, BI, Notebook tabs
- **System Bar**: Logs, Scheduler (coming soon) tabs
- **Status Bar**: API connection status (green=online, red=offline, yellow=checking)
- **Theme Toggle**: Cycles through Light (☀), Dark (☽), Tokyo Night (✦)

### Pages

#### Dashboard (`/`) - Main Data Management

The main dashboard with data management modules organized into workload and system tabs.

1. **Catalog** - Browse data catalog hierarchy
   - Hierarchical tree view (Database → Schema → Table)
   - Table detail panel with schema and metadata
   - Snapshot history viewer

2. **Ingestion** - Upload and ingest data files (tabbed interface: Single File | Bulk Upload)
   - **Single File**: Upload CSV, JSON, or Parquet files via drag-and-drop
     - File preview before ingestion
     - Auto-generated table name from filename
     - Database and schema configuration
   - **Bulk Upload**: Upload multiple files at once via drag-and-drop
     - Multi-file drag-and-drop support
     - Auto-preview with table names and schemas
     - Database, schema, and quality tier selection (bronze/silver/gold)
     - Each file becomes a separate table (table name derived from filename)
     - Import results tracking with success/failure summary
     - Supports CSV, JSON, and Parquet files
   - **API Import**: Fetch JSON data from external API endpoints
     - Support for custom HTTP headers (API keys, Bearer tokens)
     - JSON path extraction for nested data (e.g., `data.items`, `results`)
     - Automatic field name conversion (camelCase → snake_case)
     - Nested arrays/objects flattened to JSON strings
   - File/data preview before ingestion
   - Create new tables or append to existing

3. **Wrangling** - Polars-based data transformation pipeline
   - Stateful sessions with undo/redo support and 30-minute TTL
   - 50+ Polars operations organized by category:
     - **Selection & Filtering**: filter, select, head, tail, slice, sample, unique
     - **Column Operations**: rename, drop, cast, with_columns, reorder
     - **Sorting**: sort, top_k
     - **Aggregations**: group_by + agg, pivot, unpivot
     - **Joins**: join, join_asof, concat
     - **String Operations**: lower, upper, strip, replace, extract, split, contains
     - **DateTime Operations**: extract, truncate, offset
     - **Null Handling**: fill_null, drop_nulls
     - **Expressions**: when_then, window, rolling, arithmetic
   - Operation configuration forms
   - Auto-preview with debounce
   - Code generation panel showing executable Polars Python code
   - Save transformed data back to Iceberg tables

4. **Query** - SQL and Visual query interface
   - **Table Tree Panel** (left):
     - Hierarchical table browser (Database → Schema → Table)
     - SQL/Visual mode toggle in panel header
     - Schema icons colored by quality tier (bronze=amber, silver=slate, gold=yellow)
     - Search to filter tables
     - Tables are always draggable in both modes
     - Hover tooltips show row count and schema preview
     - **Right-click context menu** with SQL query templates:
       - `SELECT * FROM table LIMIT 1000` - Preview table data
       - `SELECT COUNT(*) FROM table` - Get row count
       - `SELECT with WHERE template` - Filter template with `WHERE 1=1`
       - `SELECT with GROUP BY template` - Aggregation template
   - **SQL Mode**:
     - SQL editor with syntax highlighting (CodeMirror)
     - Autocomplete for SQL keywords and table names (Ctrl+Space)
     - Click tables in tree to insert table reference
     - Drag tables from tree to insert `SELECT * FROM table LIMIT 1000`
     - Right-click tables in tree for SQL query templates (automatically switches to SQL mode)
     - Format SQL (Ctrl+Shift+F), Execute (Ctrl+Enter or F5)
     - History and Saved Queries buttons in header
   - **Visual Mode** (Visual Query Builder):
     - Drag tables from tree onto visual canvas
     - Auto-join detection with high-confidence joins created automatically
     - Create joins by dragging columns between tables or clicking link button
     - Right-click join boxes to cycle through join types (INNER → LEFT → RIGHT → FULL)
     - Click join boxes to edit join configuration in dialog
     - Join types visualized with colors: INNER (blue), LEFT (green), RIGHT (amber), FULL (purple)
     - Select columns to include in query via checkboxes
     - Filter, Sort, and Aggregation builders below canvas
     - View generated SQL and copy to clipboard
     - History and Saved Queries buttons in header
   - **Right Panel**: Toggle Query History or Saved Queries from editor headers
   - Results viewer with sticky headers and export to CSV

5. **BI** - Self-service dashboards with ECharts visualizations
   - **Dashboard Gallery**: Browse, search, and manage dashboards
     - Create new dashboards from scratch or templates
     - Duplicate existing dashboards
     - Delete dashboards with confirmation
   - **Dashboard Editor**: Design and configure dashboards
     - CSS Grid-based layout (12-column, auto-rows)
     - Add, edit, resize, and delete charts
     - Global filters panel for dashboard-wide filtering
     - Version history with rollback support
     - Dashboard settings (title, description, theme, refresh interval)
   - **Chart Builder**: Create visualizations with SQL queries
     - SQL query input with syntax highlighting
     - Live preview of chart data
     - 8 chart types: Bar, Line, Area, Pie, Donut, Scatter, Gauge, Treemap
     - Chart configuration (title, colors, labels, axes)
   - **Chart Features**:
     - Refresh individual charts
     - Export chart data to CSV
     - Edit or delete charts from dashboard
   - **Templates**: Pre-built dashboard templates
     - Blank Dashboard (starter)
     - Sales Overview (KPIs, trends, breakdowns)
     - Data Quality Monitor (quality metrics)
   - **Session Management**: Anonymous localStorage-based sessions
     - No authentication required
     - Session ID stored in browser
     - Dashboards owned by session

6. **Notebook** - Jupyter-compatible notebook environment
   - Python code execution with Jupyter kernel
   - Markdown cells for documentation
   - Cell-based execution with output display
   - Helper functions for Iceberg table access (`load_table`, `query_sql`)
   - File browser sidebar for notebook management
   - Kernel status indicator (connected/disconnected/busy)
   - Export notebooks to `.ipynb` format

7. **Logs** - Application log viewer
   - API logs tab (`/tmp/api.log`)
   - UI logs tab (`/tmp/ui.log`)
   - Auto-refresh, line count selection, download

8. **Scheduler** - Job scheduling (placeholder)
   - Currently disabled with "Coming Soon" message
   - Future: Schedule data pipelines, ingestion jobs, and query executions

#### Configurations (`/configurations`) - System Settings

Manage platform configuration with multiple tabs:

1. **Storage (S3)** - S3-compatible storage configuration
   - Endpoint URL, access key, secret key, bucket, region
   - Test connection functionality
   - Save configuration (persists to `.env` file)
   - Shows corresponding environment variables

2. **Catalog** - Iceberg catalog settings
   - Catalog name and database path
   - Read-only display (requires API restart to change)

3. **Feature Flags** - Toggle features on/off
   - `auth_enabled` - Enable/disable authentication
   - Other feature flags for controlled rollouts

4. **Security** - Authentication settings
   - View authentication status (enabled/disabled)
   - Supabase connection status
   - Auth configuration display

#### User Management (`/user-management`) - Users & Roles

Admin interface for user and role management (requires `user_management` permission):
- User account management (view, edit, deactivate users)
- Role assignment to users
- Group membership management
- Service account management for API key access

#### Gists (`/gists`) - Code Snippets

Code snippet management for sharing SQL queries and Python scripts:
- Create, edit, and delete code snippets
- Support for SQL and Python languages
- Tag-based organization and search
- Syntax highlighting with CodeMirror
- Copy to clipboard functionality
- Public/private visibility settings

#### Login (`/login`) - Authentication

Login page for authenticated access (when `auth_enabled` is true):
- Email and password authentication
- Redirects to dashboard after successful login
- "Forgot password" link (when configured)

#### Personal Settings (`/settings`) - User Preferences

Personal customization options:

1. **Appearance** - Theme selection (Light/Dark/Tokyo Night)
2. **Notifications** - Notification preferences (placeholder)
3. **API Keys** - Personal API key management (placeholder)

### Theme

Three themes available, cycled via toggle button in header:

| Theme | Icon | Description |
|-------|------|-------------|
| **Light** | Sun | Clean light theme with white backgrounds |
| **Dark** | Moon | Standard dark theme with gray backgrounds |
| **Tokyo Night** | Sparkles | Dark blue theme inspired by [Tokyo Night VS Code theme](https://github.com/tokyo-night/tokyo-night-vscode-theme) |

**Tokyo Night Color Palette**:
- Background: `#1a1b26` (dark navy)
- Foreground: `#a9b1d6` (light lavender)
- Primary: `#7aa2f7` (blue)
- Accent colors: cyan (`#7dcfff`), green (`#9ece6a`), purple (`#bb9af7`), orange (`#ff9e64`)

The SQL editor uses a custom CodeMirror theme for Tokyo Night with syntax highlighting that matches the color palette.

## REST API

**Base URL**: `http://192.168.1.18:8000`
**Interactive Docs**: `http://192.168.1.18:8000/docs` (Swagger UI)

### Health & System

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check (`{"status": "healthy"}`) |
| GET | `/info` | Platform info (S3 endpoint, warehouse, bucket) |
| GET | `/storage` | S3 bucket storage size and object count |
| GET | `/metrics` | Prometheus metrics |
| GET | `/logs` | Application logs (`?lines=100&source=api\|ui`) |

### Authentication

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/auth/status` | Check if auth is enabled, get Supabase URL |
| POST | `/auth/login` | Proxy login to Supabase GoTrue |
| POST | `/auth/refresh` | Refresh access token via GoTrue |
| GET | `/auth/user` | Get user from GoTrue (validate token) |
| GET | `/auth/me` | Get current user with permissions |
| GET | `/auth/permissions` | Get current user's permission matrix |
| POST | `/auth/sync` | Sync user from Supabase to app database |
| POST | `/auth/logout` | Log logout event |
| GET | `/auth/supabase/health` | Check Supabase GoTrue health |

**Authentication Header**: `Authorization: Bearer <jwt_token>`
**API Key Header**: `X-API-Key: sk_live_...` (for service accounts)

### Configuration

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/config` | Get current config (secrets masked) |
| PUT | `/config/s3` | Update S3 configuration |
| POST | `/config/s3/test` | Test S3 connection |
| GET | `/config/env` | Get environment variables (debugging) |

### Catalog (Namespaces & Tables)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/namespaces` | List all namespaces |
| POST | `/namespaces` | Create namespace |
| GET | `/catalog/tree` | Get full catalog hierarchy as tree |
| GET | `/tables` | List all tables |
| GET | `/tables/{namespace}` | List tables in namespace |
| POST | `/tables` | Create table |
| GET | `/tables/{namespace}/{table}/schema` | Get table schema |
| GET | `/tables/{namespace}/{table}/metadata` | Get table metadata |
| GET | `/tables/{namespace}/{table}/snapshots` | Get snapshot history |
| DELETE | `/tables/{namespace}/{table}` | Drop table |

### Ingestion

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/ingest/preview` | Preview file before ingestion |
| POST | `/ingest/{namespace}/{table}/csv` | Ingest CSV file |
| POST | `/ingest/{namespace}/{table}/json` | Ingest JSON file |
| POST | `/ingest/{namespace}/{table}/parquet` | Ingest Parquet file |
| POST | `/ingest/bulk` | Bulk import multiple files |
| POST | `/ingest/bulk/preview` | Preview bulk import |
| POST | `/ingest/api/preview` | Preview external API data |
| POST | `/ingest/{namespace}/{table}/api` | Ingest from external API |

### Query (SQL)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/query/sql` | Execute SQL query (DuckDB) |
| POST | `/query` | Query with programmatic filters |
| GET | `/query/{namespace}/{table}` | Query table |
| GET | `/query/{namespace}/{table}/count` | Get row count |

**SQL Format**: Tables use `database.schema.table` notation:
```sql
SELECT * FROM baseball.mlb2.batting LIMIT 10
SELECT b.player_id, p.w FROM baseball.mlb2.batting b
  JOIN baseball.mlb2.pitching p ON b.player_id = p.player_id
```

### Data Exploration

RESTful access with filtering, sorting, and pagination:

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/data/{db}/{schema}/{table}` | Query with URL filters |
| POST | `/data/{db}/{schema}/{table}` | Query with JSON filters |
| GET | `/data/{db}/{schema}/{table}/schema` | Get schema |
| GET | `/data/{db}/{schema}/{table}/stats` | Get column statistics |

**Filter Operators**: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains`, `startswith`, `endswith`, `in`, `notin`, `isnull`, `notnull`, `between`

**Example**:
```bash
GET /data/baseball/mlb2/batting?filter=year_id:gt:2000&limit=100
```

### Polars Wrangling

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/polars/session/start` | Start wrangling session (`?source_table=...`) |
| GET | `/polars/session/{id}` | Get session state + preview |
| DELETE | `/polars/session/{id}` | Delete session |
| POST | `/polars/session/{id}/execute` | Execute operations |
| POST | `/polars/session/{id}/undo` | Undo last operation |
| POST | `/polars/session/{id}/reset` | Reset to original |
| POST | `/polars/session/{id}/save` | Save to Iceberg table |
| POST | `/polars/session/{id}/code` | Generate Python code |
| POST | `/polars/pipeline` | Stateless execution (no session) |

### BI (Business Intelligence)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/bi/dashboards` | List dashboards for current session |
| POST | `/bi/dashboards` | Create new dashboard |
| GET | `/bi/dashboards/{id}` | Get dashboard with charts |
| PUT | `/bi/dashboards/{id}` | Update dashboard |
| DELETE | `/bi/dashboards/{id}` | Delete dashboard |
| POST | `/bi/dashboards/{id}/duplicate` | Duplicate dashboard |
| POST | `/bi/dashboards/{id}/charts` | Add chart to dashboard |
| PUT | `/bi/charts/{id}` | Update chart |
| DELETE | `/bi/charts/{id}` | Delete chart |
| POST | `/bi/charts/{id}/execute` | Execute chart query |
| POST | `/bi/charts/preview` | Preview chart data |
| POST | `/bi/dashboards/{id}/execute-all` | Execute all charts |
| GET | `/bi/dashboards/{id}/versions` | Get version history |
| POST | `/bi/dashboards/{id}/versions/{v}/restore` | Restore version |
| GET | `/bi/templates` | List available templates |

**Session Header**: All BI endpoints use `X-Session-ID` header for ownership. If not provided, uses `anon:default`.

### Notebook

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/notebook/files` | List notebook files |
| GET | `/notebook/files/{path}` | Read notebook file |
| POST | `/notebook/files/{path}` | Create notebook file |
| PUT | `/notebook/files/{path}` | Update notebook file |
| DELETE | `/notebook/files/{path}` | Delete notebook file |
| POST | `/notebook/kernel/start` | Start Jupyter kernel |
| POST | `/notebook/kernel/stop` | Stop Jupyter kernel |
| GET | `/notebook/kernel/status` | Get kernel status |
| POST | `/notebook/execute` | Execute code in kernel |
| POST | `/notebook/interrupt` | Interrupt running execution |

### Gists (Code Snippets)

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists` | List all gists |
| POST | `/gists` | Create new gist |
| GET | `/gists/{id}` | Get gist by ID |
| PUT | `/gists/{id}` | Update gist |
| DELETE | `/gists/{id}` | Delete gist |
| GET | `/gists/tags` | List all tags |
| GET | `/gists/search` | Search gists by query |

### User Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/users` | List all users |
| GET | `/users/{id}` | Get user by ID |
| PUT | `/users/{id}` | Update user |
| DELETE | `/users/{id}` | Deactivate user |
| GET | `/roles` | List all roles |
| GET | `/roles/{id}` | Get role with permissions |
| PUT | `/roles/{id}` | Update role permissions |
| GET | `/groups` | List all groups |
| POST | `/groups` | Create group |
| GET | `/groups/{id}` | Get group with members |
| PUT | `/groups/{id}` | Update group |
| DELETE | `/groups/{id}` | Delete group |
| POST | `/groups/{id}/members` | Add user to group |
| DELETE | `/groups/{id}/members/{user_id}` | Remove user from group |

### Service Accounts

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/service-accounts` | List service accounts |
| POST | `/service-accounts` | Create service account |
| GET | `/service-accounts/{id}` | Get service account |
| PUT | `/service-accounts/{id}` | Update service account |
| DELETE | `/service-accounts/{id}` | Delete service account |
| POST | `/service-accounts/{id}/rotate-key` | Rotate API key |

### Configuration v2

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/config/v2` | List all config items |
| POST | `/config/v2` | Create config item |
| GET | `/config/v2/{key}` | Get config item by key |
| PUT | `/config/v2/{key}` | Update config item |
| DELETE | `/config/v2/{key}` | Delete config item |
| GET | `/config/v2/{key}/history` | Get config version history |
| POST | `/config/v2/{key}/rollback/{version}` | Rollback to version |
| GET | `/config/v2/flags` | List feature flags |
| POST | `/config/v2/flags/{key}/toggle` | Toggle feature flag |
| GET | `/config/v2/audit` | Get audit log |

### Response Format

All data endpoints return JSON with columnar data:
```json
{
  "schema": [{"name": "player_id", "type": "string"}, ...],
  "data": {"player_id": ["abc", "def"], "year": [2020, 2021]},
  "row_count": 2,
  "total_count": 5000
}
```

## Configuration

> **Note**: For comprehensive configuration documentation including the database-backed configuration system, feature flags, and audit logging, see [docs/configuration.md](docs/configuration.md). All new features MUST use the configuration management system described there.

### Environment Setup

The API server loads configuration from environment variables. Create a `.env` file in the project root (use `.env.example` as a template):

```bash
# Copy the template
cp .env.example .env

# Edit with your credentials
nano .env
```

### API Environment Variables (`.env`)

```bash
# S3 Storage Configuration
S3_ENDPOINT=http://192.168.1.5:9000
S3_ACCESS_KEY=your_access_key
S3_SECRET_KEY=your_secret_key
S3_BUCKET=data
S3_REGION=us-east-1

# Catalog Configuration
CATALOG_NAME=catalyst

# Database Backend: 'sqlite' or 'postgresql'
CATALOG_DB_BACKEND=sqlite

# SQLite settings (when CATALOG_DB_BACKEND=sqlite)
CATALOG_DB_PATH=/home/ansible/projects/catalyst/catalog.db

# PostgreSQL settings (when CATALOG_DB_BACKEND=postgresql)
CATALOG_PG_HOST=localhost
CATALOG_PG_PORT=5432
CATALOG_PG_DATABASE=iceberg_catalog
CATALOG_PG_USER=catalyst
CATALOG_PG_PASSWORD=catalyst_secret

# Polars Configuration (for CPU compatibility on some systems)
POLARS_RTCOMPAT=1

# Container passwords (used by docker-compose)
POSTGRES_PASSWORD=catalyst_secret
GRAFANA_PASSWORD=admin
```

**Security Note**: The `.env` file contains secrets and is excluded from git via `.gitignore`. Never commit credentials to version control.

### UI Environment (`ui/.env.local`)
```bash
NEXT_PUBLIC_API_URL=http://192.168.1.18:8000
NEXT_PUBLIC_SUPABASE_URL=http://192.168.1.18:9999
NEXT_PUBLIC_SUPABASE_ANON_KEY=your-anon-key
```

### CORS Configuration

CORS (Cross-Origin Resource Sharing) is configured via environment variables to control which origins can access the API.

```bash
# Comma-separated list of allowed origins
CORS_ALLOWED_ORIGINS=http://192.168.1.18:3000,http://localhost:3000

# Whether to allow credentials (cookies, auth headers)
CORS_ALLOW_CREDENTIALS=true
```

**Configuration Options:**

| Variable | Default | Description |
|----------|---------|-------------|
| `CORS_ALLOWED_ORIGINS` | `localhost:3000,127.0.0.1:3000` | Comma-separated allowed origins |
| `CORS_ALLOW_CREDENTIALS` | `true` | Allow cookies and auth headers |

**Production Setup:**
```bash
# Single origin
CORS_ALLOWED_ORIGINS=https://catalyst.example.com

# Multiple origins
CORS_ALLOWED_ORIGINS=https://catalyst.example.com,https://app.catalyst.example.com
```

**How CORS Works with Authentication:**

The UI proxies all authentication requests through the API to avoid CORS issues with direct GoTrue access:

```
Browser → API /auth/login → Supabase GoTrue
Browser → API /auth/refresh → Supabase GoTrue
Browser → API /auth/user → Supabase GoTrue
```

This proxy pattern is implemented in `ui/src/lib/supabase/client.ts` and eliminates the need to configure CORS on the GoTrue server.

### Configuration Management

Configuration can be managed via the UI at **Configurations** page (via App Menu):

**Legacy (S3/Catalog tabs)**:
1. Update S3 settings in the **Storage (S3)** tab
2. Click **Test Connection** to verify credentials
3. Click **Save Configuration** to persist to `.env` file

**Database-backed Configuration (v2)**:
1. **App Config** tab - CRUD operations with versioning and rollback
2. **Feature Flags** tab - Toggle features on/off without deployment
3. **Audit Log** tab - Track all configuration changes

The v2 configuration system stores values in PostgreSQL with:
- Version history and rollback support
- Environment support (production, staging, development)
- Secret masking for sensitive values
- Hot-reload via cache invalidation (no API restart needed)

**API Endpoints**: `/config/v2/*` - See [docs/configuration.md](docs/configuration.md) for details.

## Technology Stack

### Backend
- **FastAPI** - Web framework
- **PyIceberg** - Apache Iceberg Python library
- **DuckDB** - SQL query engine for Arrow tables
- **PyArrow** - Arrow data format
- **Polars** - High-performance DataFrame library for wrangling
- **httpx** - Async HTTP client for API ingestion
- **Uvicorn** - ASGI server

### Frontend
- **Next.js 15** - React framework
- **React 19** - UI library
- **shadcn/ui** - Component library
- **Tailwind CSS** - Styling
- **Radix UI** - Headless components
- **Lucide React** - Icons
- **next-themes** - Theme management (Light/Dark/Tokyo Night)
- **CodeMirror 6** - SQL editor with custom Tokyo Night theme
- **@dnd-kit/core** - Drag-and-drop for Visual Query Builder
- **ECharts** - Interactive charting library for BI visualizations
- **SWR** - React hooks for data fetching with caching

### Storage
- **MinIO** - S3-compatible object storage
- **SQLite** - Iceberg catalog metadata (default)
- **PostgreSQL** - Iceberg catalog metadata (optional, for production)

### Monitoring
- **Prometheus** - Metrics collection and alerting
- **Grafana** - Metrics visualization and dashboards
- **Node Exporter** - Hardware and OS metrics
- **prometheus-client** - Python metrics library

### Authentication
- **Supabase GoTrue** - Identity provider and JWT issuer
- **PyJWT** - JWT validation in Python
- **@supabase/supabase-js** - Supabase client for frontend

## Authentication

### Overview

Catalyst uses Supabase GoTrue for authentication, with a feature flag to enable/disable auth platform-wide. When disabled, all endpoints are accessible anonymously with full permissions.

### Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│                  AuthProvider + Supabase Client                 │
└──────────────────────────────┬──────────────────────────────────┘
                               │ JWT Token in Authorization header
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                      API (FastAPI)                              │
│                    AuthMiddleware                               │
│         Validates JWT with Supabase JWT Secret                  │
│         Syncs users to PostgreSQL on first login                │
└──────────────────────────────┬──────────────────────────────────┘
                               │
        ┌──────────────────────┼──────────────────────┐
        ▼                      ▼                      ▼
┌───────────────┐      ┌───────────────┐      ┌───────────────┐
│ Supabase      │      │ PostgreSQL    │      │ Feature Flag  │
│ GoTrue        │      │ Users Table   │      │ auth_enabled  │
│ (JWT issuer)  │      │ Roles/Groups  │      │               │
└───────────────┘      └───────────────┘      └───────────────┘
```

### Enabling Authentication

Authentication is controlled by the `auth_enabled` feature flag. To enable:

**Via API:**
```bash
POST /config/v2/flags/auth_enabled/toggle
```

**Via SQL:**
```sql
UPDATE feature_flags SET enabled = true WHERE flag_key = 'auth_enabled';
```

**Via Environment Variable (fallback):**
```bash
FEATURE_AUTH_ENABLED=true
```

### User Registration

**Self-service signup is disabled by default** (`SUPABASE_DISABLE_SIGNUP=true`). This is intentional for production security - only administrators can create user accounts.

**Creating the Initial Admin User:**

Use the setup script during deployment:
```bash
./docker/scripts/create-admin-user.sh admin@example.com "SecurePassword123!"
```

Or interactively:
```bash
./docker/scripts/create-admin-user.sh
# Follow prompts for email and password
```

**Creating Additional Users (Admin API):**
```bash
curl -X POST http://localhost:9999/admin/users \
  -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" \
  -H "Content-Type: application/json" \
  -d '{"email": "user@example.com", "password": "password", "email_confirm": true}'
```

**Temporarily Enable Self-Service Signup:**
```bash
# In .env
SUPABASE_DISABLE_SIGNUP=false
# Then restart: docker compose restart supabase-auth
```

### Auth Flow

1. **Login Request**: UI sends credentials to `/auth/login` (API proxy to GoTrue)
2. **Token Issued**: GoTrue validates credentials, returns JWT access and refresh tokens
3. **API Requests**: UI includes JWT in `Authorization: Bearer <token>` header
4. **Token Validation**: AuthMiddleware validates JWT using the Supabase JWT secret
5. **User Sync**: On first login, user is synced from Supabase to PostgreSQL `users` table
6. **First User**: The first user to login becomes a super admin with full access

### API Proxy for GoTrue

Direct browser access to GoTrue causes CORS issues. The API provides proxy endpoints:

| Endpoint | Purpose |
|----------|---------|
| `POST /auth/login` | Proxy to GoTrue `/token?grant_type=password` |
| `POST /auth/refresh` | Proxy to GoTrue `/token?grant_type=refresh_token` |
| `GET /auth/user` | Proxy to GoTrue `/user` |
| `GET /auth/status` | Check if auth is enabled and get Supabase URL |
| `GET /auth/me` | Get current user with permissions |
| `POST /auth/sync` | Sync user from Supabase to app database |
| `POST /auth/logout` | Log logout event (token clearing is client-side) |

### JWT Validation

The API validates JWTs using the Supabase JWT secret:

```python
# Token validation handles tokens without 'aud' claim
try:
    payload = jwt.decode(token, jwt_secret, algorithms=["HS256"], audience="authenticated")
except (jwt.InvalidAudienceError, jwt.MissingRequiredClaimError):
    # GoTrue might not include 'aud' claim
    payload = jwt.decode(token, jwt_secret, algorithms=["HS256"], options={"verify_aud": False})
```

### Database Schema

Auth tables in PostgreSQL (`04-auth-schema.sql`):

| Table | Purpose |
|-------|---------|
| `users` | Application users linked to Supabase via `supabase_id` |
| `roles` | Personas (Data Engineer, Business Analyst, Data Scientist, Viewer) |
| `role_permissions` | Module access levels per role |
| `groups` | Team groupings for additional permissions |
| `group_permissions` | Module access levels per group |
| `user_groups` | Many-to-many user-group membership |
| `service_accounts` | API key-based access for programmatic use |
| `auth_audit_log` | Security audit trail |

### Permission Model

**Access Levels:**
- `none` - No access
- `reader` - Read-only access
- `contributor` - Full read/write access

**Modules:**
- `catalog`, `ingestion`, `wrangling`, `query`, `bi`, `notebook`
- `logs`, `scheduler`, `configurations`, `user_management`

**Effective Permissions:** Max of role permissions + group permissions

**Super Admin:** Bypasses all permission checks (first user to login)

### Default Roles

| Role | Description |
|------|-------------|
| Data Engineer | Full access to all data platform features |
| Business Analyst | Read catalog/query, full BI access |
| Data Scientist | Read/write wrangling/notebook, read catalog |
| Viewer (default) | Read-only catalog and query access |

### Environment Configuration

```bash
# Supabase Configuration (required when auth_enabled is true)
SUPABASE_URL=http://192.168.1.18:9999
SUPABASE_ANON_KEY=your-anon-key
SUPABASE_SERVICE_KEY=your-service-key
SUPABASE_JWT_SECRET=your-super-secret-jwt-token-with-at-least-32-characters
```

### Frontend Integration

The UI automatically includes the auth token in API requests:

```typescript
// api.ts - Global auth token management
let globalAuthToken: string | null = null;

export function setAuthToken(token: string | null) {
  globalAuthToken = token;
}

// Called by AuthProvider when session changes
// All API requests automatically include Authorization header
```

**AuthProvider** (`ui/src/components/auth/auth-provider.tsx`):
- Checks `/auth/status` on mount to determine if auth is enabled
- Manages Supabase session and listens for auth state changes
- Syncs user to backend database on login
- Provides `useAuth()` hook with user info and permission helpers

**PermissionGate** (`ui/src/components/auth/permission-gate.tsx`):
- Conditional rendering based on user permissions
- Hides UI elements user cannot access

### Public Endpoints

These endpoints are always accessible without authentication:

```python
PUBLIC_ENDPOINTS = {
    "/health",
    "/docs",
    "/openapi.json",
    "/redoc",
    "/auth/status",
    "/auth/login",
    "/auth/refresh",
    "/metrics",
}
```

### Service Accounts (API Keys)

For programmatic access without user authentication:

1. Create a service account with a role
2. Generate an API key (stored as bcrypt hash)
3. Use `X-API-Key` header instead of Bearer token

```bash
curl -H "X-API-Key: sk_live_..." http://localhost:8000/tables
```

## Key Implementation Details

### SQL Query Execution
The `/query/sql` endpoint uses DuckDB to execute SQL against Iceberg tables:
1. Parses SQL to extract referenced table names (supports `database.schema.table`, `schema.table`, and `table` formats)
2. Loads only the referenced tables from the catalog (not all tables)
3. Creates DuckDB databases and schemas matching Iceberg hierarchy
4. Registers tables using standard three-level notation: `database.schema.table`
5. Executes SQL directly

**Performance**: Only tables referenced in the query are loaded, making queries efficient even with large catalogs.

**Example:**
```sql
SELECT * FROM baseball.bronze.batting
JOIN baseball.bronze.pitching ON batting.player_id = pitching.player_id
```

The Iceberg table identifier format (`database.schema.table`) is used directly in SQL queries.

### NaN Handling
Float NaN/Infinity values are sanitized to `null` before JSON serialization to prevent errors.

### Polars Wrangling System
The Polars-based wrangling system provides stateful data transformation:

1. **Sessions**: Each wrangling session maintains:
   - Current DataFrame state
   - Operation history for undo/redo
   - Source table reference
   - 30-minute TTL with automatic cleanup

2. **Operations**: 50+ transformation operations including:
   - Filter (eq, ne, gt, lt, in, contains, regex, etc.)
   - Group by with aggregations (sum, mean, min, max, count, etc.)
   - Join operations (inner, left, right, outer, semi, anti)
   - Window functions (sum, mean, rank over partition)
   - String manipulations (lower, upper, replace, extract, etc.)
   - DateTime extractions (year, month, day, hour, etc.)

3. **Code Generation**: Generates executable Python code that reproduces transformations:
   ```python
   import polars as pl
   df = load_table("baseball.imported.batting")
   df = df.filter(pl.col("year") > 2000)
   df = df.sort("year", descending=True)
   df = df.group_by("team").agg(pl.col("runs").sum())
   ```

4. **Pydantic Models**: Uses `serialization_alias` for fields that shadow BaseModel attributes:
   ```python
   class SessionStartResponse(BaseModel):
       session_id: str
       schema_: list[dict[str, Any]] = Field(serialization_alias="schema")
       row_count: int
   ```

### Visual Query Builder
The visual query builder provides a drag-and-drop interface for constructing SQL queries:

1. **Architecture**: Uses `@dnd-kit/core` for drag-and-drop functionality with a canvas-based approach
   - Tables are draggable from the tree panel onto the visual canvas or SQL editor
   - Dropping on SQL editor inserts `SELECT * FROM table LIMIT 1000`
   - Dropping on visual canvas adds table card to canvas
   - Columns within table cards are both draggable and droppable for creating joins
   - Tables are always draggable regardless of current mode (SQL or Visual)

2. **Join Detection Algorithm** (`join-detection.ts`):
   - Automatically suggests joins based on column name patterns
   - **High confidence**: Matching ID columns (`id`, `_id`, `_key`, `_pk`) or FK patterns (`table_id` to `id`)
   - **Medium confidence**: Matching column names ending in `_id`, `_key`, or exact name matches
   - Considers type compatibility (integers, strings, UUIDs, timestamps)
   - **Auto-join**: High-confidence joins are automatically created when adding tables

3. **Join Interaction** (`join-line.tsx`):
   - Joins visualized as colored boxes between table cards
   - **Left-click**: Opens join configuration dialog to edit join type, columns, or delete
   - **Right-click**: Cycles through join types (INNER → LEFT → RIGHT → FULL → INNER)
   - Join boxes show join type label and column names

4. **SQL Generation** (`sql-generator.ts`):
   - Builds SELECT clause from selected columns (or `*` if none selected)
   - Constructs JOIN graph using BFS traversal
   - Handles connected components (warns about unjoined tables)
   - Sanitizes identifiers to prevent SQL injection
   - Auto-adds `LIMIT 1000` for safety

5. **State Management**: Uses React state with immutable updates
   ```typescript
   interface VisualQueryState {
     tables: CanvasTable[];           // Tables on canvas with positions
     joins: JoinConfig[];             // Join configurations
     selectedColumns: SelectedColumn[]; // Columns to SELECT
     filters: FilterGroup;            // WHERE conditions
     sorts: SortConfig[];             // ORDER BY columns
     aggregation: AggregationConfig;  // GROUP BY and aggregates
   }
   ```

6. **Join Types**: INNER (blue), LEFT (green), RIGHT (amber), FULL (purple)

7. **UI Organization**:
   - SQL/Visual mode toggle moved to Table Tree panel header
   - History and Saved Queries buttons in SQL Editor and Visual Builder headers
   - Database icons colored by quality tier (bronze=amber, silver=slate, gold=yellow)

### API-Based Ingestion
The API import feature allows ingesting data from external REST APIs:

1. **Data Fetching**: Uses `httpx` async client with configurable timeout
2. **Authentication**: Supports custom HTTP headers for API keys, Bearer tokens, etc.
3. **JSON Path Extraction**: Navigate nested responses using dot notation (e.g., `data.items.records`)
   - Auto-detects common array keys (`data`, `results`, `items`, `records`, `rows`) if no path specified
4. **Data Normalization**:
   - Nested arrays/objects are serialized to JSON strings
   - All records normalized to have the same keys (handles sparse data)
   - Field names converted from camelCase to snake_case
5. **Table Creation**: When `create_table: true`, the table is created from the actual API response schema (not the preview schema) to ensure all fields are captured

Example usage:
```python
# Preview API data
POST /ingest/api/preview
{
    "url": "https://api.example.com/users",
    "headers": {"Authorization": "Bearer token123"},
    "json_path": "data.users",
    "limit": 100
}

# Ingest into new table
POST /ingest/myapp.bronze/users/api
{
    "url": "https://api.example.com/users",
    "headers": {"Authorization": "Bearer token123"},
    "json_path": "data.users",
    "mode": "overwrite",
    "create_table": true
}
```

## Logs

- **API Logs**: `/tmp/api.log`
- **UI Logs**: `/tmp/ui.log`

View with:
```bash
tail -f /tmp/api.log
tail -f /tmp/ui.log
```

Or use the Logs tab in the UI.
