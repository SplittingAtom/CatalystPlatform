# Gists Module Specification

## Overview

The Gists module provides a cross-module service for saving, organizing, and sharing code snippets and text-based content within the Catalyst Data Platform. Users can store SQL queries, JSON configurations, YAML files, Python code, and other text fragments with configurable visibility scopes and tagging for organization.

### Goals

1. **Personal Code Library**: Enable users to save and organize reusable code fragments
2. **Team Collaboration**: Share gists within groups for team knowledge sharing
3. **Cross-Module Integration**: Insert gists into notebooks, SQL editor, and other tools
4. **Discoverability**: Find gists quickly via tags, search, and filtering
5. **Version Control**: Track changes to gists over time

### Non-Goals

- Real-time collaborative editing (last-write-wins for Phase 1)
- Git repository integration (future consideration)
- Binary file storage (text-only)
- Gist embedding in external applications (Phase 1)
- Syntax execution/validation (editor-only, no runtime)

---

## User Stories

### Gist Creator

| ID | Story | Priority |
|----|-------|----------|
| GC-1 | As a data engineer, I want to save a SQL query as a gist so I can reuse it later | Must Have |
| GC-2 | As a data engineer, I want to add tags to my gist so I can find it easily | Must Have |
| GC-3 | As a data engineer, I want to set visibility (Private/Group/Public) for my gist | Must Have |
| GC-4 | As a data engineer, I want to edit an existing gist and see version history | Must Have |
| GC-5 | As a data engineer, I want to select code in the SQL editor and save it as a gist | Should Have |
| GC-6 | As a data engineer, I want to create multi-file gists for related code | Should Have |
| GC-7 | As a data engineer, I want to fork a public gist to create my own version | Could Have |

### Gist Consumer

| ID | Story | Priority |
|----|-------|----------|
| GU-1 | As a data analyst, I want to browse my saved gists in a popup dialog | Must Have |
| GU-2 | As a data analyst, I want to search gists by title, content, or tags | Must Have |
| GU-3 | As a data analyst, I want to copy gist content to clipboard | Must Have |
| GU-4 | As a data analyst, I want to insert a gist directly into the SQL editor | Must Have |
| GU-5 | As a data analyst, I want to insert a gist into a notebook cell | Should Have |
| GU-6 | As a data analyst, I want to browse public gists from other users | Should Have |
| GU-7 | As a data analyst, I want to star/favorite gists for quick access | Should Have |

### Team Collaboration

| ID | Story | Priority |
|----|-------|----------|
| GT-1 | As a team lead, I want to share gists with one or more groups | Must Have |
| GT-2 | As a team member, I want to view gists shared with any of my groups | Must Have |
| GT-3 | As a team lead, I want to see who created and modified shared gists | Should Have |
| GT-4 | As a team lead, I want to add/remove group access to existing gists | Should Have |

---

## Architecture

### System Context

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Catalyst Platform                               │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────┐ ┌───────────┐ ┌───────────┐ ┌─────────┐ ┌────────┐ ┌────────┐ │
│  │ Catalog │ │ Ingestion │ │ Wrangling │ │  Query  │ │   BI   │ │Notebook│ │
│  └─────────┘ └───────────┘ └───────────┘ └────┬────┘ └────────┘ └────┬───┘ │
│                                               │                       │      │
│                                               └───────────┬───────────┘      │
│                                                           │                  │
│  ┌────────────────────────────────────────────────────────┴────────────────┐│
│  │                         Gists Service (Cross-Module)                     ││
│  │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐         ││
│  │  │  Gist Storage   │  │  Tag Management │  │  Share/Scope    │         ││
│  │  └─────────────────┘  └─────────────────┘  └─────────────────┘         ││
│  └──────────────────────────────────────────────────────────────────────────┘│
│                                      │                                       │
│  ┌───────────────────────────────────┴───────────────────────────────────┐  │
│  │                      Data Layer (PostgreSQL)                           │  │
│  │  gists │ gist_files │ gist_versions │ gist_tags │ gist_group_access   │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Component Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        Gists Module (Frontend)                               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │                    Gists Dialog (Modal Popup)                         │  │
│  │  ┌──────────────┐  ┌───────────────────────────────────────────────┐ │  │
│  │  │   Sidebar    │  │              Main Content                      │ │  │
│  │  │              │  │  ┌─────────────────────────────────────────┐  │ │  │
│  │  │  [My Gists]  │  │  │  Search/Filter Bar                      │  │ │  │
│  │  │  [Starred]   │  │  └─────────────────────────────────────────┘  │ │  │
│  │  │  [Group]     │  │  ┌─────────────────────────────────────────┐  │ │  │
│  │  │  [Public]    │  │  │  Gist List / Gist Detail View           │  │ │  │
│  │  │              │  │  │                                          │  │ │  │
│  │  │  ─────────── │  │  │  - Title, description                   │  │ │  │
│  │  │  Tags:       │  │  │  - Language/syntax highlighting         │  │ │  │
│  │  │  [sql]       │  │  │  - Tags, visibility scope               │  │ │  │
│  │  │  [python]    │  │  │  - Actions: Copy, Insert, Edit, Delete  │  │ │  │
│  │  │  [json]      │  │  │                                          │  │ │  │
│  │  └──────────────┘  │  └─────────────────────────────────────────┘  │ │  │
│  │                    └───────────────────────────────────────────────┘ │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │                    Create/Edit Gist Dialog                            │  │
│  │  ┌─────────────────────────────────────────────────────────────────┐ │  │
│  │  │  Title: [________________]  Language: [SQL     ▾]               │ │  │
│  │  │  Description: [______________________________________]          │ │  │
│  │  │  Visibility: (●) Private  ( ) Group [Select ▾]  ( ) Public     │ │  │
│  │  │  Tags: [sql] [reporting] [+]                                    │ │  │
│  │  │  ┌─────────────────────────────────────────────────────────┐   │ │  │
│  │  │  │  -- Code Editor with Syntax Highlighting                │   │ │  │
│  │  │  │  SELECT * FROM sales.gold.daily_metrics                 │   │ │  │
│  │  │  │  WHERE date >= CURRENT_DATE - INTERVAL '7 days'         │   │ │  │
│  │  │  └─────────────────────────────────────────────────────────┘   │ │  │
│  │  │                                       [Cancel]  [Save Gist]    │ │  │
│  │  └─────────────────────────────────────────────────────────────────┘ │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │              Context Menu Integration (Future)                        │  │
│  │  ┌───────────────────────┐                                           │  │
│  │  │  Selection detected   │                                           │  │
│  │  │  ─────────────────────│                                           │  │
│  │  │  Save to Gist...      │                                           │  │
│  │  │  Insert from Gist...  │                                           │  │
│  │  └───────────────────────┘                                           │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                        Gists Module (Backend)                                │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │   Gist API      │  │    Tag API      │  │   Search API    │             │
│  │                 │  │                 │  │                 │             │
│  │  CRUD ops       │  │  Tag CRUD       │  │  Full-text      │             │
│  │  Version hist   │  │  Tag suggest    │  │  Tag filter     │             │
│  │  Fork/Clone     │  │  Popular tags   │  │  Scope filter   │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
│           │                    │                    │                       │
│           └────────────────────┼────────────────────┘                       │
│                                ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    PostgreSQL (Metadata)                             │   │
│  │  gists │ gist_files │ gist_versions │ gist_tags │ gist_stars        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Frontend Component Hierarchy

```
ui/src/components/gists/
├── index.ts
├── gists-dialog.tsx              # Main modal popup
├── gist-sidebar.tsx              # Navigation sidebar
├── gist-list.tsx                 # List of gists
├── gist-card.tsx                 # Individual gist preview
├── gist-detail.tsx               # Full gist view with files
├── gist-editor.tsx               # Create/edit gist form
├── gist-code-editor.tsx          # CodeMirror editor with syntax
├── gist-file-tabs.tsx            # Multi-file tab bar
├── gist-tags-input.tsx           # Tag input with autocomplete
├── gist-visibility-selector.tsx  # Scope selection
├── gist-version-history.tsx      # Version history panel
├── gist-search.tsx               # Search and filter bar
├── gist-context-menu.tsx         # Right-click menu for editors
└── gist-insert-picker.tsx        # Quick insert dialog
```

---

## UI/UX Design

### Access Point: User Identity Menu

The Gists popup is accessed from the user identity dropdown in the header:

```
┌───────────────────────────────────────────────────────────────────────────────┐
│ [Menu] │ Catalog │ Ingestion │ Wrangling │ Query │ BI │    │ ● API │ [User ▾]│
│                                                                      │         │
│                                                           ┌──────────┴───────┐│
│                                                           │  John Doe        ││
│                                                           │  john@company.com││
│                                                           │  ─────────────────││
│                                                           │  📋 My Gists     ││  <- Opens Gists Dialog
│                                                           │  ⚙️  Settings     ││
│                                                           │  🚪 Sign Out     ││
│                                                           └──────────────────┘│
└───────────────────────────────────────────────────────────────────────────────┘
```

### Gists Dialog (Main View)

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│  📋 Gists                                                              [✕]     │
├─────────────────────────────────────────────────────────────────────────────────┤
│  ┌────────────────┐  ┌───────────────────────────────────────────────────────┐ │
│  │                │  │ 🔍 Search gists...              [+ New Gist]          │ │
│  │  📂 My Gists   │  ├───────────────────────────────────────────────────────┤ │
│  │  ⭐ Starred    │  │                                                        │ │
│  │  👥 Group      │  │  ┌─────────────────────────────────────────────────┐  │ │
│  │  🌐 Public     │  │  │ 🔒 Daily Sales Report Query                      │  │ │
│  │                │  │  │ SQL • sales, reporting • Updated 2h ago         │  │ │
│  │  ────────────  │  │  │ SELECT date, SUM(amount) FROM sales.gold...     │  │ │
│  │  Tags:         │  │  └─────────────────────────────────────────────────┘  │ │
│  │  ┌──────────┐  │  │                                                        │ │
│  │  │ sql (12) │  │  │  ┌─────────────────────────────────────────────────┐  │ │
│  │  └──────────┘  │  │  │ 👥 API Config Template                          │  │ │
│  │  ┌──────────┐  │  │  │ JSON • api, config • Updated 1d ago             │  │ │
│  │  │python (8)│  │  │  │ { "endpoint": "https://...", "headers": {...   │  │ │
│  │  └──────────┘  │  │  └─────────────────────────────────────────────────┘  │ │
│  │  ┌──────────┐  │  │                                                        │ │
│  │  │ json (5) │  │  │  ┌─────────────────────────────────────────────────┐  │ │
│  │  └──────────┘  │  │  │ 🌐 Common Data Transformations                   │  │ │
│  │  ┌──────────┐  │  │  │ Python • polars, transform • Updated 3d ago     │  │ │
│  │  │ yaml (3) │  │  │  │ def clean_nulls(df): return df.drop_nulls()...  │  │ │
│  │  └──────────┘  │  │  └─────────────────────────────────────────────────┘  │ │
│  │                │  │                                                        │ │
│  └────────────────┘  └───────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### Gist Detail View

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│  📋 Gists                                                              [✕]     │
├─────────────────────────────────────────────────────────────────────────────────┤
│  ┌────────────────┐  ┌───────────────────────────────────────────────────────┐ │
│  │                │  │ ← Back to List                                         │ │
│  │  📂 My Gists   │  ├───────────────────────────────────────────────────────┤ │
│  │  ⭐ Starred    │  │                                                        │ │
│  │  👥 Group      │  │  Daily Sales Report Query                    [⭐] [⋮] │ │
│  │  🌐 Public     │  │  ──────────────────────────────────────────────────── │ │
│  │                │  │  🔒 Private • SQL • Created by John Doe               │ │
│  │  ────────────  │  │  Tags: [sales] [reporting] [daily]                    │ │
│  │  Tags:         │  │  Updated 2 hours ago • Version 3                      │ │
│  │  ┌──────────┐  │  │                                                        │ │
│  │  │ sql (12) │  │  │  Description:                                         │ │
│  │  └──────────┘  │  │  Query for generating daily sales metrics for the     │ │
│  │  ┌──────────┐  │  │  executive dashboard. Includes YoY comparison.        │ │
│  │  │python (8)│  │  │                                                        │ │
│  │  └──────────┘  │  │  ┌─────────────────────────────────────────────────┐  │ │
│  │  ┌──────────┐  │  │  │ query.sql                                       │  │ │
│  │  │ json (5) │  │  │  ├─────────────────────────────────────────────────┤  │ │
│  │  └──────────┘  │  │  │  1 │ SELECT                                     │  │ │
│  │  ┌──────────┐  │  │  │  2 │   date,                                    │  │ │
│  │  │ yaml (3) │  │  │  │  3 │   SUM(amount) as total_sales,              │  │ │
│  │  └──────────┘  │  │  │  4 │   COUNT(*) as transaction_count            │  │ │
│  │                │  │  │  5 │ FROM sales.gold.transactions               │  │ │
│  │                │  │  │  6 │ WHERE date >= CURRENT_DATE - 30            │  │ │
│  │                │  │  │  7 │ GROUP BY date                              │  │ │
│  │                │  │  │  8 │ ORDER BY date DESC                         │  │ │
│  │                │  │  └─────────────────────────────────────────────────┘  │ │
│  │                │  │                                                        │ │
│  │                │  │  [📋 Copy] [➡️ Insert to SQL] [✏️ Edit] [🕐 History]   │ │
│  │                │  │                                                        │ │
│  └────────────────┘  └───────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### Create/Edit Gist Dialog

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│  New Gist                                                              [✕]     │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  Title *                                                                         │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │ Daily Sales Report Query                                                   │  │
│  └───────────────────────────────────────────────────────────────────────────┘  │
│                                                                                  │
│  Description                                                                     │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │ Query for generating daily sales metrics for the executive dashboard.      │  │
│  │ Includes year-over-year comparison.                                        │  │
│  └───────────────────────────────────────────────────────────────────────────┘  │
│                                                                                  │
│  Visibility                                                                      │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │  (●) Private - Only you can see                                            │  │
│  │  ( ) Group   - Shared with selected groups                                 │  │
│  │      [✓] Data Engineering Team                                             │  │
│  │      [✓] Analytics Team                                                    │  │
│  │      [ ] Platform Admins                                                   │  │
│  │      [ ] Data Science Team                                                 │  │
│  │  ( ) Public  - Anyone in the organization can see                          │  │
│  └───────────────────────────────────────────────────────────────────────────┘  │
│                                                                                  │
│  Tags                                                                            │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │ [sales ✕] [reporting ✕] [daily ✕]  [+ Add tag...]                         │  │
│  └───────────────────────────────────────────────────────────────────────────┘  │
│  Suggestions: quarterly, monthly, analytics, dashboard                           │
│                                                                                  │
│  Files                                                                           │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │ [query.sql] [+ Add File]                                                   │  │
│  ├───────────────────────────────────────────────────────────────────────────┤  │
│  │  Filename: query.sql              Language: [SQL          ▾]              │  │
│  │  ┌─────────────────────────────────────────────────────────────────────┐  │  │
│  │  │  SELECT                                                              │  │  │
│  │  │    date,                                                             │  │  │
│  │  │    SUM(amount) as total_sales,                                       │  │  │
│  │  │    COUNT(*) as transaction_count                                     │  │  │
│  │  │  FROM sales.gold.transactions                                        │  │  │
│  │  │  WHERE date >= CURRENT_DATE - INTERVAL '30 days'                     │  │  │
│  │  │  GROUP BY date                                                       │  │  │
│  │  │  ORDER BY date DESC                                                  │  │  │
│  │  └─────────────────────────────────────────────────────────────────────┘  │  │
│  └───────────────────────────────────────────────────────────────────────────┘  │
│                                                                                  │
│                                                     [Cancel]  [Save Gist]       │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### Context Menu Integration (Future - Phase 2)

When text is selected in the SQL Editor or Notebook:

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│  Query                                                                          │
├─────────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────────────────────────────────────────────────────────────────┐│
│  │  SELECT                                                                      ││
│  │    █████████████████████████████████                                        ││
│  │    █SUM(amount) as total_sales,    █  ┌───────────────────────────┐         ││
│  │    █COUNT(*) as transaction_count  █  │ 📋 Copy                    │         ││
│  │    █████████████████████████████████  │ ✂️  Cut                     │         ││
│  │  FROM sales.gold.transactions         │ ─────────────────────────── │         ││
│  │  WHERE date >= CURRENT_DATE - 30      │ 💾 Save to Gist...         │ <- New  ││
│  │                                       │ 📥 Insert from Gist...     │ <- New  ││
│  │                                       └───────────────────────────┘         ││
│  └─────────────────────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────────────────────┘
```

### Quick Insert Picker

For inserting gists without opening the full dialog:

```
┌───────────────────────────────────────────┐
│ 📥 Insert Gist                     [✕]    │
├───────────────────────────────────────────┤
│ 🔍 Search...                              │
├───────────────────────────────────────────┤
│ Recent:                                   │
│ ├─ Daily Sales Report Query (SQL)         │
│ ├─ API Config Template (JSON)             │
│ └─ Common Data Transformations (Python)   │
├───────────────────────────────────────────┤
│ Starred:                                  │
│ ├─ Standard ETL Pipeline (SQL)            │
│ └─ Polars Aggregation Helpers (Python)    │
└───────────────────────────────────────────┘
```

---

## Data Model

### PostgreSQL Schema

```sql
-- Gist visibility enum
CREATE TYPE gist_visibility AS ENUM ('private', 'group', 'public');

-- Supported languages for syntax highlighting
CREATE TYPE gist_language AS ENUM (
    'sql',
    'python',
    'json',
    'yaml',
    'javascript',
    'typescript',
    'markdown',
    'text',
    'bash',
    'toml',
    'xml',
    'csv'
);

-- Main gists table
CREATE TABLE gists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title VARCHAR(255) NOT NULL,
    description TEXT,
    owner_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    visibility gist_visibility NOT NULL DEFAULT 'private',
    is_starred BOOLEAN DEFAULT FALSE,  -- Owner's star status
    fork_of UUID REFERENCES gists(id) ON DELETE SET NULL,    -- If forked from another gist
    version INTEGER NOT NULL DEFAULT 1,
    view_count INTEGER DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Gist-group access (many-to-many for group visibility)
-- When visibility = 'group', gist is accessible to members of these groups
CREATE TABLE gist_group_access (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    granted_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    granted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (gist_id, group_id)
);

-- Gist files (multi-file support)
CREATE TABLE gist_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    filename VARCHAR(255) NOT NULL,
    language gist_language NOT NULL DEFAULT 'text',
    content TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    UNIQUE (gist_id, filename)
);

-- Gist version history
CREATE TABLE gist_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    files JSONB NOT NULL,  -- Snapshot of all files at this version
    change_type VARCHAR(20) CHECK (change_type IN ('create', 'update', 'restore')),
    changed_by UUID REFERENCES users(id) ON DELETE SET NULL,
    changed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    change_reason TEXT,
    UNIQUE (gist_id, version)
);

-- Tags table (normalized)
CREATE TABLE gist_tags (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(50) NOT NULL UNIQUE,
    usage_count INTEGER DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Gist-tag association
CREATE TABLE gist_tag_associations (
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES gist_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (gist_id, tag_id)
);

-- User stars (for non-owned gists)
CREATE TABLE gist_stars (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    gist_id UUID NOT NULL REFERENCES gists(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (user_id, gist_id)
);

-- Full-text search index
CREATE INDEX idx_gists_search ON gists USING gin(
    to_tsvector('english', coalesce(title, '') || ' ' || coalesce(description, ''))
);

-- Other indexes
CREATE INDEX idx_gists_owner ON gists(owner_id);
CREATE INDEX idx_gists_visibility ON gists(visibility);
CREATE INDEX idx_gists_updated ON gists(updated_at DESC);
CREATE INDEX idx_gist_files_gist ON gist_files(gist_id);
CREATE INDEX idx_gist_versions_gist ON gist_versions(gist_id, version DESC);
CREATE INDEX idx_gist_tags_name ON gist_tags(name);
CREATE INDEX idx_gist_tags_usage ON gist_tags(usage_count DESC);
CREATE INDEX idx_gist_stars_user ON gist_stars(user_id);
CREATE INDEX idx_gist_group_access_gist ON gist_group_access(gist_id);
CREATE INDEX idx_gist_group_access_group ON gist_group_access(group_id);
```

### TypeScript Interfaces

```typescript
// types/gists.ts

export type GistVisibility = 'private' | 'group' | 'public';

export type GistLanguage =
  | 'sql'
  | 'python'
  | 'json'
  | 'yaml'
  | 'javascript'
  | 'typescript'
  | 'markdown'
  | 'text'
  | 'bash'
  | 'toml'
  | 'xml'
  | 'csv';

export interface Gist {
  id: string;
  title: string;
  description?: string;
  ownerId: string;
  ownerName?: string;  // Populated on fetch
  ownerEmail?: string;
  visibility: GistVisibility;
  groups: GistGroupAccess[];  // Groups with access (when visibility = 'group')
  isStarred: boolean;
  starCount: number;
  forkOf?: string;
  version: number;
  viewCount: number;
  tags: GistTag[];
  files: GistFile[];
  createdAt: string;
  updatedAt: string;
}

export interface GistGroupAccess {
  groupId: string;
  groupName: string;
  grantedAt: string;
  grantedBy?: string;
}

export interface GistFile {
  id: string;
  gistId: string;
  filename: string;
  language: GistLanguage;
  content: string;
  displayOrder: number;
  createdAt: string;
  updatedAt: string;
}

export interface GistTag {
  id: string;
  name: string;
  usageCount: number;
}

export interface GistVersion {
  id: string;
  gistId: string;
  version: number;
  title: string;
  description?: string;
  files: GistFile[];
  changeType: 'create' | 'update' | 'restore';
  changedBy?: string;
  changedByName?: string;
  changedAt: string;
  changeReason?: string;
}

export interface GistStar {
  userId: string;
  gistId: string;
  createdAt: string;
}

// Request/Response types
export interface CreateGistRequest {
  title: string;
  description?: string;
  visibility: GistVisibility;
  groupIds?: string[];  // Required if visibility = 'group', can share with multiple groups
  tags: string[];       // Tag names, will be created if not exist
  files: {
    filename: string;
    language: GistLanguage;
    content: string;
  }[];
}

export interface UpdateGistRequest {
  title?: string;
  description?: string;
  visibility?: GistVisibility;
  groupIds?: string[];  // Replace all group access (set empty array to remove all)
  tags?: string[];
  files?: {
    id?: string;      // Existing file ID (omit for new files)
    filename: string;
    language: GistLanguage;
    content: string;
    delete?: boolean; // Set to true to delete this file
  }[];
  changeReason?: string;
}

export interface GistListFilters {
  scope: 'my' | 'starred' | 'group' | 'public';
  groupIds?: string[];  // Filter by specific groups (optional)
  tags?: string[];
  language?: GistLanguage;
  search?: string;
  page?: number;
  limit?: number;
  sortBy?: 'updated' | 'created' | 'title' | 'stars';
  sortOrder?: 'asc' | 'desc';
}

export interface GistListResponse {
  gists: Gist[];
  total: number;
  page: number;
  limit: number;
  hasMore: boolean;
}

export interface TagSuggestion {
  name: string;
  usageCount: number;
}
```

---

## API Endpoints

### Gist CRUD

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists` | List gists with filters |
| POST | `/gists` | Create new gist |
| GET | `/gists/{id}` | Get gist with files |
| PUT | `/gists/{id}` | Update gist |
| DELETE | `/gists/{id}` | Delete gist |
| POST | `/gists/{id}/fork` | Fork a gist |

### Version History

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists/{id}/versions` | List version history |
| GET | `/gists/{id}/versions/{version}` | Get specific version |
| POST | `/gists/{id}/versions/{version}/restore` | Restore to version |

### Stars

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/gists/{id}/star` | Star a gist |
| DELETE | `/gists/{id}/star` | Unstar a gist |
| GET | `/gists/starred` | List user's starred gists |

### Group Access

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists/{id}/groups` | List groups with access to gist |
| POST | `/gists/{id}/groups` | Add group access (body: `{groupId}`) |
| DELETE | `/gists/{id}/groups/{groupId}` | Remove group access |
| PUT | `/gists/{id}/groups` | Replace all group access (body: `{groupIds}`) |

### Tags

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists/tags` | List all tags with usage counts |
| GET | `/gists/tags/suggestions` | Get tag suggestions based on partial input |
| GET | `/gists/tags/popular` | Get most used tags |

### Search

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/gists/search` | Full-text search across gists |

---

## Integration Points

### SQL Editor Integration

Insert gist content into the SQL editor:

```typescript
// ui/src/components/query/sql-editor.tsx

// Add callback for gist insertion
interface SqlEditorProps {
  // ... existing props
  onInsertGist?: () => void;  // Opens gist picker
}

// In the editor, handle insertion:
function insertGistContent(content: string) {
  const cursor = editorView.state.selection.main.head;
  editorView.dispatch({
    changes: { from: cursor, to: cursor, insert: content },
  });
}
```

### Notebook Integration

Insert gist as a new cell:

```typescript
// ui/src/components/notebook/notebook-editor.tsx

function insertGistAsCell(gist: Gist) {
  const file = gist.files[0];  // Use primary file
  const cellType = file.language === 'markdown' ? 'markdown' : 'code';

  addCell({
    type: cellType,
    content: file.content,
    metadata: {
      gistId: gist.id,
      gistTitle: gist.title,
    },
  });
}
```

### Context Menu Integration

Add context menu items to editors:

```typescript
// ui/src/lib/gist-context-menu.ts

export function registerGistContextMenu(editor: EditorView) {
  return EditorView.domEventHandlers({
    contextmenu(event, view) {
      const selection = view.state.selection.main;
      if (!selection.empty) {
        // Show custom context menu with gist options
        showGistContextMenu(event, {
          selectedText: view.state.sliceDoc(selection.from, selection.to),
          onSaveToGist: (text) => openSaveToGistDialog(text),
          onInsertFromGist: () => openGistPicker((gist) => {
            insertAtCursor(view, gist.files[0].content);
          }),
        });
        event.preventDefault();
      }
    },
  });
}
```

### Shared Utilities

| Component | Location | Usage in Gists Module |
|-----------|----------|----------------------|
| CodeMirror | `ui/src/components/query/sql-editor.tsx` | Syntax-highlighted code editor |
| Tokyo Night theme | `ui/src/components/query/tokyo-night-theme.ts` | Editor theme |
| Tag input | shadcn/ui `Badge` + custom | Tag management |
| Modal dialogs | shadcn/ui `Dialog` | Gists dialog, edit dialog |

---

## Security Considerations

### Access Control

1. **Visibility Enforcement**:
   - `private`: Only owner can view/edit
   - `group`: Owner and group members can view; only owner can edit
   - `public`: All authenticated users can view; only owner can edit

2. **Group Membership Validation**:
   - Verify user is member of group before showing group gists
   - Verify user can share to group before setting `visibility: 'group'`

3. **Fork Permissions**:
   - Can fork any public gist
   - Can fork group gists if member of the group
   - Cannot fork private gists

### Input Validation

```python
# api/routes/gists.py

from pydantic import BaseModel, validator, constr

class CreateGistRequest(BaseModel):
    title: constr(min_length=1, max_length=255)
    description: str | None = None
    visibility: Literal['private', 'group', 'public']
    group_ids: list[str] | None = None  # Multiple groups can have access
    tags: list[constr(min_length=1, max_length=50, pattern=r'^[a-z0-9-]+$')]
    files: list[GistFileCreate]

    @validator('files')
    def validate_files(cls, v):
        if not v:
            raise ValueError('At least one file is required')
        if len(v) > 10:
            raise ValueError('Maximum 10 files per gist')
        return v

    @validator('tags')
    def validate_tags(cls, v):
        if len(v) > 10:
            raise ValueError('Maximum 10 tags per gist')
        return v

    @validator('group_ids')
    def validate_group_ids(cls, v, values):
        if values.get('visibility') == 'group':
            if not v or len(v) == 0:
                raise ValueError('At least one group_id required when visibility is group')
            if len(v) > 20:
                raise ValueError('Maximum 20 groups per gist')
        return v
```

### Content Security

1. **Size Limits**:
   - Max file content: 1MB per file
   - Max total gist size: 5MB
   - Max files per gist: 10

2. **No Executable Content**:
   - Content is stored and displayed only
   - No server-side execution of gist content

3. **XSS Prevention**:
   - All content rendered with proper escaping
   - CodeMirror handles syntax highlighting safely

---

## Feature Flag

The Gists module is controlled by the `gists_enabled` feature flag in the database.

### Feature Flag Configuration

```sql
-- Add to feature_flags table
INSERT INTO feature_flags (flag_key, enabled, description, created_at)
VALUES (
    'gists_enabled',
    false,
    'Enable the Gists module for saving and sharing code snippets',
    NOW()
);
```

### Environment Variable Fallback

```bash
# In .env (fallback when database is unavailable)
FEATURE_GISTS_ENABLED=false
```

### Checking the Flag

**Backend:**
```python
# api/routes/gists.py
from core.feature_flags import is_feature_enabled

@router.get("/gists")
async def list_gists(...):
    if not await is_feature_enabled("gists_enabled"):
        raise HTTPException(status_code=404, detail="Gists feature is not enabled")
    # ... rest of endpoint
```

**Frontend:**
```typescript
// ui/src/components/gists/gists-menu-item.tsx
import { useFeatureFlag } from '@/hooks/use-feature-flags';

export function GistsMenuItem() {
  const { enabled: gistsEnabled } = useFeatureFlag('gists_enabled');

  if (!gistsEnabled) return null;

  return (
    <DropdownMenuItem onClick={() => openGistsDialog()}>
      <FileCode className="mr-2 h-4 w-4" />
      My Gists
    </DropdownMenuItem>
  );
}
```

### Enabling the Feature

**Via API:**
```bash
POST /config/v2/flags/gists_enabled/toggle
```

**Via SQL:**
```sql
UPDATE feature_flags SET enabled = true WHERE flag_key = 'gists_enabled';
```

### Dependencies

The Gists feature requires:
- `auth_enabled` = true (users must be authenticated to own gists)

If `auth_enabled` is false, the Gists menu item will not appear even if `gists_enabled` is true.

---

## Implementation Phases

### Phase 1: Core Functionality (Week 1-2)

**Backend:**
- Database migrations for gists tables
- Gist CRUD endpoints
- Basic search with visibility filtering
- Version history tracking

**Frontend:**
- Gists dialog accessible from user menu
- List view with filtering (My/Starred/Group/Public)
- Create/edit gist form
- Single-file gists with syntax highlighting
- Copy to clipboard functionality

**Deliverables:**
- Users can create, view, edit, delete private gists
- Basic tag support
- Version history viewing

### Phase 2: Collaboration & Tags (Week 3-4)

**Backend:**
- Tag management endpoints
- Tag suggestions and popularity
- Group visibility enforcement
- Star/unstar endpoints

**Frontend:**
- Tag autocomplete input
- Popular tags sidebar
- Group sharing selector
- Star/favorite functionality
- Full-text search

**Deliverables:**
- Group-scoped gists work correctly
- Tag-based organization
- Starred gists list

### Phase 3: Multi-File & Integration (Week 5-6)

**Backend:**
- Multi-file gist support
- Fork endpoint

**Frontend:**
- Multi-file tab interface
- File add/remove in editor
- Fork gist functionality
- Insert to SQL editor button
- Insert to notebook button

**Deliverables:**
- Multi-file gists
- Cross-module insertion
- Forking public/group gists

### Phase 4: Context Menu & Polish (Week 7-8)

**Backend:**
- Performance optimization
- View count tracking

**Frontend:**
- Right-click "Save to Gist" in SQL editor
- Right-click "Insert from Gist" in SQL editor
- Quick insert picker dialog
- Recent gists list
- Keyboard shortcuts

**Deliverables:**
- Seamless editor integration
- Quick access patterns
- Production-ready UX

---

## Technical Decisions

### Why Modal Dialog vs. Dedicated Page

**Decision**: Modal popup accessible from user menu

**Rationale:**
1. **Cross-Module Access**: Available from any tab without navigation
2. **Quick Actions**: Fast insert/copy operations without page switch
3. **Context Preservation**: SQL editor state preserved while browsing gists
4. **Space Efficiency**: Full-screen modal provides enough room

**Trade-offs:**
- Less screen real estate than dedicated page
- Modal state management complexity

### Why Multi-File Support

**Decision**: Support up to 10 files per gist

**Rationale:**
1. **Related Code**: Keep related files together (e.g., SQL + config)
2. **GitHub Parity**: Matches familiar gist UX
3. **Use Cases**: Schema + sample data, Python + tests

**Implementation:**
- Files stored in separate table with ordering
- Primary file (order=0) used for previews
- Tab interface for file switching

### State Management

**Approach**: React Context + SWR for data fetching

```typescript
// ui/src/lib/gists-context.tsx

interface GistsContextValue {
  isOpen: boolean;
  openGists: () => void;
  closeGists: () => void;
  selectedGist: Gist | null;
  setSelectedGist: (gist: Gist | null) => void;
  insertTarget: 'sql' | 'notebook' | null;
  setInsertTarget: (target: 'sql' | 'notebook' | null) => void;
}

export const GistsContext = createContext<GistsContextValue | null>(null);
```

### Caching Strategy

```typescript
// ui/src/lib/gists-api.ts

export function useGists(filters: GistListFilters) {
  return useSWR(
    ['gists', filters],
    () => fetchGists(filters),
    {
      revalidateOnFocus: false,
      dedupingInterval: 30000,  // 30 seconds
    }
  );
}

export function useGist(id: string) {
  return useSWR(
    ['gist', id],
    () => fetchGist(id),
    {
      revalidateOnFocus: false,
    }
  );
}
```

---

## Risk Assessment

| Risk | Likelihood | Impact | Mitigation | Status |
|------|------------|--------|------------|--------|
| Large gist content slows UI | Medium | Medium | Virtualized rendering, content pagination | Mitigated |
| Tag explosion (too many tags) | Medium | Low | Tag limit per gist, suggestion-based input | Mitigated |
| Group permission complexity | Low | High | Reuse existing group membership checks | Mitigated |
| Context menu browser compatibility | Medium | Low | Fallback to toolbar buttons | Accepted |
| Search performance at scale | Low | Medium | PostgreSQL full-text search, indexed | Mitigated |
| Version history storage growth | Low | Medium | Configurable retention policy | Deferred |

---

## Success Metrics

| Metric | Target |
|--------|--------|
| Gist creation time | < 10 seconds |
| Gist search response | < 200ms |
| Insert to editor | < 500ms |
| User adoption | 30% of users create 1+ gist within 30 days |
| Reuse rate | 50% of gists used more than once |
| Group sharing | 20% of gists shared with groups |

---

## Pre-Implementation Checklist

Complete before starting Phase 1:

- [ ] **Authentication integration confirmed** (0.5 days)
  - Verify user menu dropdown exists
  - Confirm current user context available

- [ ] **Database migration setup** (0.5 days)
  - Create migration script for gists tables
  - Test JSONB operations for version history
  - Verify cascade deletes

- [ ] **CodeMirror integration POC** (1 day)
  - Test syntax highlighting for all supported languages
  - Verify Tokyo Night theme works
  - Test read-only mode for viewing

- [ ] **Modal dialog prototype** (0.5 days)
  - Create large modal with sidebar layout
  - Test responsiveness
  - Verify z-index above other modals

**Total Pre-Implementation Time:** 2.5 days

---

## Frontend Dependencies

Add to `ui/package.json`:

```json
{
  "dependencies": {
    "@codemirror/lang-json": "^6.0.1",
    "@codemirror/lang-yaml": "^6.0.0",
    "@codemirror/lang-python": "^6.1.4",
    "@codemirror/lang-javascript": "^6.2.1",
    "@codemirror/lang-markdown": "^6.2.3"
  }
}
```

| Package | Version | Size (gzipped) | Purpose |
|---------|---------|----------------|---------|
| `@codemirror/lang-json` | ^6.0.1 | ~5KB | JSON syntax |
| `@codemirror/lang-yaml` | ^6.0.0 | ~4KB | YAML syntax |
| `@codemirror/lang-python` | ^6.1.4 | ~12KB | Python syntax |
| `@codemirror/lang-javascript` | ^6.2.1 | ~15KB | JS/TS syntax |
| `@codemirror/lang-markdown` | ^6.2.3 | ~8KB | Markdown syntax |

Note: SQL syntax (`@codemirror/lang-sql`) already installed for Query module.

---

## Appendix: File Structure

```
api/
├── routes/
│   └── gists.py                    # Gist API endpoints
├── models/
│   └── gists.py                    # Pydantic models
└── core/
    └── gists_repository.py         # Data access layer

ui/src/
├── components/
│   └── gists/
│       ├── index.ts
│       ├── gists-dialog.tsx        # Main modal
│       ├── gist-sidebar.tsx        # Navigation
│       ├── gist-list.tsx           # List view
│       ├── gist-card.tsx           # Preview card
│       ├── gist-detail.tsx         # Full view
│       ├── gist-editor.tsx         # Create/edit form
│       ├── gist-code-editor.tsx    # CodeMirror wrapper
│       ├── gist-file-tabs.tsx      # Multi-file tabs
│       ├── gist-tags-input.tsx     # Tag input
│       ├── gist-visibility-selector.tsx
│       ├── gist-version-history.tsx
│       ├── gist-search.tsx
│       ├── gist-context-menu.tsx   # Right-click menu
│       └── gist-insert-picker.tsx  # Quick insert
├── lib/
│   ├── gists-api.ts                # API client
│   └── gists-context.tsx           # React context
└── types/
    └── gists.ts                    # TypeScript types

docker/postgres/init/
└── 05-gists-schema.sql             # Database schema
```

---

## Appendix: Keyboard Shortcuts

| Shortcut | Action | Context |
|----------|--------|---------|
| `Ctrl+Shift+G` | Open Gists dialog | Global |
| `Ctrl+S` | Save gist | Edit dialog |
| `Escape` | Close dialog | Any dialog |
| `Ctrl+C` | Copy gist content | Detail view |
| `Enter` | Insert selected gist | Picker dialog |

---

*Specification Version: 1.0*
*Created: 2026-01-20*
*Status: Draft - Pending Review*
