# Architecture

## System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (UI)                           │
│         Next.js 15 + React 19 + shadcn/ui + Tailwind           │
│                    http://localhost:3000                        │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (API)                            │
│            FastAPI + PyIceberg + DuckDB + Polars               │
│                    http://localhost:8000                        │
└─────────────────────────────────────────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
┌───────────────┐     ┌───────────────┐     ┌───────────────┐
│ SQLite Catalog│     │ MinIO S3      │     │ Supabase Auth │
│ (catalog.db)  │     │ 192.168.1.5   │     │ :9999/:3002   │
└───────────────┘     └───────────────┘     └───────────────┘
```

## Technology Stack

### Frontend
| Technology | Version | Purpose |
|------------|---------|---------|
| Next.js | 15 | React framework |
| React | 19 | UI library |
| shadcn/ui | - | Component library |
| Tailwind CSS | 3 | Styling |
| Radix UI | - | Headless components |
| Lucide React | - | Icons |
| next-themes | - | Dark mode |
| @dnd-kit | - | Drag and drop |

### Backend
| Technology | Version | Purpose |
|------------|---------|---------|
| FastAPI | - | Web framework |
| PyIceberg | - | Iceberg Python library |
| DuckDB | - | SQL query engine |
| Polars | - | High-performance DataFrames |
| PyArrow | - | Arrow data format |
| Uvicorn | - | ASGI server |
| JupyterLab | - | Interactive notebooks |

### Storage
| Technology | Purpose |
|------------|---------|
| MinIO | S3-compatible object storage |
| SQLite | Iceberg catalog metadata |

### Authentication
| Technology | Purpose |
|------------|---------|
| Supabase GoTrue | Authentication service |
| PostgreSQL | User profiles and audit logs |
| PostgREST | RESTful API for PostgreSQL |

## Data Model

### Namespace Hierarchy
```
Domain (e.g., baseball, sales, mlb)
└── Database (e.g., imported, raw, processed)
    └── Table (e.g., batting, people, pitching)
        └── Fields (columns with types)
```

### Quality Tiers
- **bronze** - Raw, unprocessed data
- **silver** - Cleaned, validated data
- **gold** - Aggregated, business-ready data

### Naming Convention
- Lowercase only
- Start with a letter
- Letters, numbers, underscores allowed
- Format: `domain.database.table`

## Directory Structure

```
/home/ansible/projects/explorer/
├── api/
│   ├── __init__.py
│   ├── main.py              # FastAPI app (40+ endpoints)
│   └── routes/
│       └── polars_wrangle.py  # Polars wrangling routes
├── auth/                    # Authentication module
│   ├── models.py            # User, Role models
│   ├── config.py            # Supabase config
│   └── dependencies.py      # FastAPI auth dependencies
├── config/
│   └── settings.py          # S3 and catalog config
├── core/
│   ├── catalog.py           # Iceberg catalog
│   ├── ingestion.py         # Data ingestion
│   ├── query.py             # Query execution
│   ├── wrangling.py         # Legacy transformations
│   └── polars_wrangling/    # Polars wrangling module
├── models/
│   ├── domain.py            # Domain models
│   └── wrangling.py         # Wrangling operation models
├── notebooks/
│   └── data_platform.ipynb  # JupyterLab notebook
├── ui/
│   ├── app/
│   │   ├── layout.tsx       # Root layout
│   │   ├── page.tsx         # Main page
│   │   ├── login/           # Login page
│   │   ├── admin/           # Admin page
│   │   └── globals.css      # Global styles
│   ├── components/
│   │   ├── auth/            # Auth components
│   │   ├── ingestion/       # Ingestion UI
│   │   ├── wrangling/       # Wrangling UI
│   │   ├── query/           # Query UI
│   │   ├── logs/            # Logs UI
│   │   ├── notebook/        # Notebook UI
│   │   └── ui/              # shadcn components
│   └── lib/
│       ├── api.ts           # API client
│       ├── polars-api.ts    # Polars API client
│       └── supabase.ts      # Supabase client
├── docs/                    # Documentation
├── catalog.db               # SQLite catalog
└── CLAUDE.md               # Project overview
```

## Data Flow

### Ingestion Flow
```
File Upload → Parse → Validate Schema → Convert to Arrow → Write to Iceberg → Update Catalog
```

### Query Flow
```
SQL Query → Preprocess Table Names → Load Iceberg Tables → Convert to Arrow → Register in DuckDB → Execute → Sanitize NaN → Return JSON
```

### Wrangling Flow
```
Start Session → Load Table → Apply Operations → Preview → Undo/Redo → Save to Table
```

## Key Design Decisions

### SQL Execution with DuckDB
DuckDB is used for SQL queries because:
- Fast in-memory analytics
- Native Arrow support
- No server required
- SQL standard compliant

### Table Name Preprocessing
Dotted table names (`baseball.imported.batting`) are converted to underscores (`baseball_imported_batting`) because DuckDB interprets dots as catalog/schema separators.

### NaN Handling
Float NaN and Infinity values are sanitized to `null` before JSON serialization to prevent client-side errors.

### Polars for Wrangling
Polars was chosen for data wrangling because:
- High performance (Rust-based)
- Expressive API
- Native Arrow support
- Lazy evaluation support

### JupyterLab for Notebooks
JupyterLab was chosen because:
- Industry standard for data science
- Rich ecosystem of extensions
- Familiar interface for data practitioners
- Excellent visualization support

## Security

### Current Implementation
- Supabase authentication with JWT
- Role-based access control (Admin, Editor, Viewer)
- CORS configured for specific origins
- JupyterLab runs without token for ease of use

### Production Recommendations
- Enable JupyterLab authentication
- Use environment variables for all secrets
- Add rate limiting
- Enable HTTPS
- Restrict CORS origins

## Scalability Notes

### Current Limitations
- Single API server
- In-memory query processing
- SQLite catalog (single writer)
- Log files on local disk

### Scaling Options
- Multiple API replicas behind load balancer
- Switch to REST/Hive Metastore catalog
- External log aggregation (ELK, CloudWatch)
- Distributed query engine (Trino, Spark)
