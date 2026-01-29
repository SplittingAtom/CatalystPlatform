# Analytics Module Analysis for Catalyst

**Date**: 2026-01-28
**Status**: Pre-Specification
**Author**: AI Analysis

## Executive Summary

Catalyst already has a solid **BI/Insights module** with 20+ chart types, dashboard management, versioning, and SQL gist integration. To become a full **Analytics** platform comparable to Superset/Metabase, you need to add: **semantic layer**, **caching**, **sharing/collaboration**, **alerts**, **exports**, and **AI-powered features**.

---

## Tool Comparison

### 1. Apache Superset
**Focus**: Enterprise data exploration & visualization

| Strength | Description |
|----------|-------------|
| **80+ chart types** | Most comprehensive viz library |
| **SQL IDE** | Advanced query editor with autocomplete |
| **Semantic layer** | Virtual metrics, calculated columns |
| **Embedded SDK** | API-first design for embedding |
| **Caching layer** | Redis-based query caching |
| **Cross-filters** | Dashboard-wide filter propagation |
| **Drill-down** | Click-through exploration |

**Tech**: Python/Flask, React, SQLAlchemy, Celery
**Links**: [Apache Superset](https://superset.apache.org/) | [GitHub](https://github.com/apache/superset)

---

### 2. Metabase
**Focus**: Self-service analytics for non-technical users

| Strength | Description |
|----------|-------------|
| **Visual query builder** | No-code question builder |
| **Data modeling** | Models that combine/clean tables |
| **Metabot AI** | Natural language → SQL |
| **Alerts** | Slack/email notifications |
| **Embedding** | React SDK + iframe options |
| **Row-level security** | Fine-grained permissions |
| **Collections** | Organized content management |

**Tech**: Clojure, React, H2/PostgreSQL
**Links**: [Metabase](https://www.metabase.com/) | [GitHub](https://github.com/metabase/metabase)

---

### 3. Lightdash
**Focus**: dbt-native BI with metrics layer

| Strength | Description |
|----------|-------------|
| **dbt integration** | Define metrics in YAML |
| **Semantic layer** | Single source of truth for metrics |
| **Version control** | Git-based dashboard versioning |
| **Preview environments** | Test changes before deploy |
| **CI/CD validation** | Automated content checks |
| **Self-service** | Non-technical user friendly |

**Tech**: TypeScript, React, dbt Core
**Links**: [Lightdash](https://www.lightdash.com/) | [GitHub](https://github.com/lightdash/lightdash)

---

### 4. Chartbrew
**Focus**: Client reporting & embedding

| Strength | Description |
|----------|-------------|
| **API data sources** | REST API, Firebase, Supabase |
| **White-labeling** | Full branding customization |
| **Embedded reports** | Password-protected embeds |
| **AI assistant** | Generate charts via chat |
| **Anomaly detection** | Auto-detect data issues |
| **Templates** | Pre-built dashboard templates |
| **Alerts** | Email/Slack/webhook triggers |

**Tech**: Node.js, React, MongoDB/MySQL
**Links**: [Chartbrew](https://chartbrew.com/) | [GitHub](https://github.com/chartbrew/chartbrew)

---

### 5. SPSS Statistics
**Focus**: Statistical analysis & research

| Strength | Description |
|----------|-------------|
| **Advanced statistics** | Regression, ANOVA, survival analysis |
| **AI output assistant** | watsonx.ai powered insights |
| **Predictive modeling** | Neural networks, decision trees |
| **Bootstrapping** | Statistical resampling |
| **Conjoint analysis** | Market research capabilities |
| **Data preparation** | Built-in ETL features |

**Tech**: Proprietary (IBM)
**Links**: [IBM SPSS](https://www.ibm.com/products/spss-statistics)

---

## What Catalyst Already Has

### Complete (Production Ready)

| Feature | Status |
|---------|--------|
| **Dashboard CRUD** | Create, edit, delete, duplicate |
| **Dashboard versioning** | Full history with restore |
| **20 chart types** | Bar, line, pie, scatter, gauge, treemap, heatmap, funnel, radar, waterfall, boxplot, sankey, sunburst, candlestick, parallel, calendar, KPI, table |
| **Drag-drop editor** | Grid layout with resize |
| **SQL data source** | Direct SQL queries via DuckDB |
| **Gist integration** | Saved SQL as reusable data sources |
| **Visual query builder** | No-code table/join/filter |
| **Schema detection** | Auto-categorize numeric/category/date |
| **Theme support** | Light, Dark, Tokyo Night |
| **ECharts rendering** | Canvas-based, 100K+ data points |

### Partial (Schema/Stub Only)

| Feature | Status |
|---------|--------|
| Global filters | Schema defined, no UI |
| Auto-refresh | Settings stored, not implemented |
| Sharing | Phase 5 stub, needs auth |

### Missing (Needed for Analytics)

| Category | Missing Features |
|----------|------------------|
| **Caching** | Query result caching, cache invalidation |
| **Sharing** | Public links, embed codes, permissions |
| **Alerts** | Email/Slack notifications on thresholds |
| **Exports** | CSV, PDF, scheduled reports |
| **AI** | Natural language queries, chart suggestions |
| **Semantic Layer** | Metric definitions, calculated fields |
| **Collaboration** | Comments, annotations, concurrent editing |
| **Administration** | Usage analytics, audit logs, governance |

---

## Feature Requirements Matrix

### Tier 1: Core Analytics (Must Have)

| Feature | Superset | Metabase | Lightdash | Chartbrew | Priority |
|---------|:--------:|:--------:|:---------:|:---------:|:--------:|
| Query caching | ✅ | ✅ | ✅ | ✅ | **P0** |
| Dashboard sharing | ✅ | ✅ | ✅ | ✅ | **P0** |
| Global filters UI | ✅ | ✅ | ✅ | ✅ | **P0** |
| CSV/Excel export | ✅ | ✅ | ✅ | ✅ | **P0** |
| Dashboard permissions | ✅ | ✅ | ✅ | ✅ | **P0** |
| Scheduled refresh | ✅ | ✅ | ✅ | ✅ | **P1** |
| Email delivery | ✅ | ✅ | ✅ | ✅ | **P1** |
| Drill-down | ✅ | ✅ | ✅ | ❌ | **P1** |

### Tier 2: Self-Service (Should Have)

| Feature | Superset | Metabase | Lightdash | Chartbrew | Priority |
|---------|:--------:|:--------:|:---------:|:---------:|:--------:|
| Semantic layer/metrics | ✅ | ✅ | ✅ | ❌ | **P1** |
| Cross-filtering | ✅ | ✅ | ✅ | ❌ | **P1** |
| Calculated fields | ✅ | ✅ | ✅ | ❌ | **P2** |
| Alert thresholds | ✅ | ✅ | ❌ | ✅ | **P2** |
| Slack/webhook alerts | ❌ | ✅ | ✅ | ✅ | **P2** |
| PDF export | ✅ | ❌ | ❌ | ✅ | **P2** |
| Embedded analytics | ✅ | ✅ | ❌ | ✅ | **P2** |

### Tier 3: AI & Advanced (Nice to Have)

| Feature | Superset | Metabase | Lightdash | Chartbrew | Priority |
|---------|:--------:|:--------:|:---------:|:---------:|:--------:|
| Natural language queries | ❌ | ✅ | ❌ | ✅ | **P3** |
| AI chart suggestions | ❌ | ❌ | ❌ | ✅ | **P3** |
| Anomaly detection | ❌ | ❌ | ❌ | ✅ | **P3** |
| Predictive analytics | ❌ | ❌ | ❌ | ❌ | **P4** |
| Statistical analysis | ❌ | ❌ | ❌ | ❌ | **P4** |

---

## Proposed Analytics Module Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         ANALYTICS MODULE                                 │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐   │
│  │  Semantic   │  │   Query     │  │  Dashboard  │  │   Export    │   │
│  │   Layer     │  │   Cache     │  │   Engine    │  │   Engine    │   │
│  │             │  │             │  │             │  │             │   │
│  │ - Metrics   │  │ - Redis     │  │ - Sharing   │  │ - CSV       │   │
│  │ - Dims      │  │ - TTL       │  │ - Embed     │  │ - PDF       │   │
│  │ - Calcs     │  │ - Invalidate│  │ - Filters   │  │ - Schedule  │   │
│  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘   │
│                                                                         │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐   │
│  │   Alert     │  │   AI        │  │  Collab     │  │   Admin     │   │
│  │   Engine    │  │   Assistant │  │   Engine    │  │   Console   │   │
│  │             │  │             │  │             │  │             │   │
│  │ - Threshold │  │ - NL→SQL    │  │ - Comments  │  │ - Usage     │   │
│  │ - Schedule  │  │ - Suggest   │  │ - Annotate  │  │ - Audit     │   │
│  │ - Notify    │  │ - Summarize │  │ - Concurrent│  │ - Govern    │   │
│  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘   │
│                                                                         │
├─────────────────────────────────────────────────────────────────────────┤
│                    EXISTING BI MODULE (FOUNDATION)                      │
│  Dashboards │ Charts │ SQL Queries │ Gists │ Visual Builder │ ECharts  │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Database Schema Additions

```sql
-- Semantic Layer
CREATE TABLE analytics_metrics (
    id UUID PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    label VARCHAR(255),
    description TEXT,
    table_identifier VARCHAR(255),  -- catalog.namespace.table
    expression TEXT NOT NULL,       -- SQL expression
    format VARCHAR(50),             -- number, currency, percent
    aggregation VARCHAR(50),        -- sum, avg, count, min, max
    filters JSONB,                  -- default filters
    owner_id UUID,
    group_access JSONB,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE analytics_dimensions (
    id UUID PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    label VARCHAR(255),
    table_identifier VARCHAR(255),
    expression TEXT NOT NULL,
    data_type VARCHAR(50),
    hierarchy_id UUID,              -- for drill-down paths
    owner_id UUID,
    created_at TIMESTAMP
);

-- Alerts
CREATE TABLE analytics_alerts (
    id UUID PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    chart_id UUID REFERENCES bi_charts(id),
    metric_id UUID REFERENCES analytics_metrics(id),
    condition VARCHAR(50),          -- gt, lt, eq, change_pct
    threshold NUMERIC,
    notification_channels JSONB,    -- [{type: 'email', target: '...'}, {type: 'slack', ...}]
    schedule_cron VARCHAR(100),
    is_active BOOLEAN DEFAULT true,
    last_triggered_at TIMESTAMP,
    owner_id UUID,
    created_at TIMESTAMP
);

CREATE TABLE analytics_alert_history (
    id UUID PRIMARY KEY,
    alert_id UUID REFERENCES analytics_alerts(id),
    triggered_at TIMESTAMP,
    value NUMERIC,
    threshold NUMERIC,
    notification_sent JSONB,
    status VARCHAR(50)
);

-- Sharing & Embedding
CREATE TABLE analytics_share_links (
    id UUID PRIMARY KEY,
    dashboard_id UUID REFERENCES bi_dashboards(id),
    chart_id UUID REFERENCES bi_charts(id),
    token VARCHAR(64) UNIQUE,
    access_type VARCHAR(50),        -- view, interact, embed
    password_hash VARCHAR(255),
    expires_at TIMESTAMP,
    allowed_filters JSONB,
    branding JSONB,                 -- white-label options
    view_count INTEGER DEFAULT 0,
    created_by UUID,
    created_at TIMESTAMP
);

-- Scheduled Reports
CREATE TABLE analytics_scheduled_reports (
    id UUID PRIMARY KEY,
    name VARCHAR(255),
    dashboard_id UUID REFERENCES bi_dashboards(id),
    format VARCHAR(50),             -- pdf, csv, png
    schedule_cron VARCHAR(100),
    recipients JSONB,               -- [{type: 'email', address: '...'}, ...]
    filters JSONB,
    is_active BOOLEAN DEFAULT true,
    last_sent_at TIMESTAMP,
    owner_id UUID,
    created_at TIMESTAMP
);

-- Collaboration
CREATE TABLE analytics_comments (
    id UUID PRIMARY KEY,
    dashboard_id UUID REFERENCES bi_dashboards(id),
    chart_id UUID REFERENCES bi_charts(id),
    parent_id UUID REFERENCES analytics_comments(id),
    content TEXT,
    author_id UUID,
    resolved BOOLEAN DEFAULT false,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE analytics_annotations (
    id UUID PRIMARY KEY,
    chart_id UUID REFERENCES bi_charts(id),
    annotation_type VARCHAR(50),    -- point, range, line
    x_value TEXT,
    x_end TEXT,
    y_value NUMERIC,
    label TEXT,
    color VARCHAR(20),
    author_id UUID,
    created_at TIMESTAMP
);

-- Query Cache Metadata
CREATE TABLE analytics_cache_entries (
    id UUID PRIMARY KEY,
    query_hash VARCHAR(64) UNIQUE,
    table_identifiers JSONB,        -- tables referenced
    created_at TIMESTAMP,
    expires_at TIMESTAMP,
    hit_count INTEGER DEFAULT 0,
    last_hit_at TIMESTAMP
);

-- Usage Analytics
CREATE TABLE analytics_usage_log (
    id UUID PRIMARY KEY,
    event_type VARCHAR(50),         -- view, execute, export, share
    dashboard_id UUID,
    chart_id UUID,
    user_id UUID,
    session_id VARCHAR(100),
    metadata JSONB,
    created_at TIMESTAMP
);
```

---

## API Endpoints to Add

### Semantic Layer
```
POST   /analytics/metrics                 # Create metric definition
GET    /analytics/metrics                 # List metrics
GET    /analytics/metrics/{id}            # Get metric
PUT    /analytics/metrics/{id}            # Update metric
DELETE /analytics/metrics/{id}            # Delete metric
POST   /analytics/metrics/{id}/execute    # Execute metric query

POST   /analytics/dimensions              # Create dimension
GET    /analytics/dimensions              # List dimensions
```

### Alerts
```
POST   /analytics/alerts                  # Create alert
GET    /analytics/alerts                  # List alerts
PUT    /analytics/alerts/{id}             # Update alert
DELETE /analytics/alerts/{id}             # Delete alert
POST   /analytics/alerts/{id}/test        # Test alert trigger
GET    /analytics/alerts/{id}/history     # Alert history
```

### Sharing
```
POST   /analytics/share                   # Create share link
GET    /analytics/share/{token}           # Get shared dashboard (public)
POST   /analytics/share/{token}/verify    # Verify password
DELETE /analytics/share/{id}              # Revoke share link

POST   /analytics/embed                   # Generate embed code
```

### Exports
```
POST   /analytics/export/csv              # Export to CSV
POST   /analytics/export/pdf              # Export to PDF
POST   /analytics/export/png              # Export chart as image
GET    /analytics/export/{id}/download    # Download export file
```

### Scheduled Reports
```
POST   /analytics/reports                 # Create scheduled report
GET    /analytics/reports                 # List reports
PUT    /analytics/reports/{id}            # Update report
DELETE /analytics/reports/{id}            # Delete report
POST   /analytics/reports/{id}/run        # Run report now
```

### Cache Management
```
GET    /analytics/cache/stats             # Cache statistics
POST   /analytics/cache/invalidate        # Invalidate cache
DELETE /analytics/cache/clear             # Clear all cache
```

### AI Assistant
```
POST   /analytics/ai/query                # Natural language → SQL
POST   /analytics/ai/suggest              # Suggest charts for data
POST   /analytics/ai/summarize            # Summarize chart/dashboard
```

---

## UI Components to Add

### New Components
```
ui/src/components/analytics/
├── semantic/
│   ├── metrics-manager.tsx          # CRUD for metrics
│   ├── metric-editor.tsx            # Metric expression builder
│   ├── dimensions-manager.tsx       # CRUD for dimensions
│   └── dimension-editor.tsx
├── alerts/
│   ├── alerts-list.tsx              # Alert management
│   ├── alert-editor.tsx             # Configure thresholds
│   └── alert-history.tsx            # View trigger history
├── sharing/
│   ├── share-dialog.tsx             # Generate share links
│   ├── embed-dialog.tsx             # Embed code generator
│   └── public-dashboard.tsx         # Public dashboard viewer
├── exports/
│   ├── export-dialog.tsx            # Export options
│   ├── pdf-preview.tsx              # PDF preview
│   └── scheduled-reports.tsx        # Manage schedules
├── collaboration/
│   ├── comments-panel.tsx           # Dashboard comments
│   ├── annotation-layer.tsx         # Chart annotations
│   └── presence-indicator.tsx       # Who's viewing
├── ai/
│   ├── ai-assistant-panel.tsx       # Chat interface
│   ├── nl-query-input.tsx           # Natural language input
│   └── suggestion-cards.tsx         # AI recommendations
└── admin/
    ├── usage-dashboard.tsx          # Analytics of analytics
    ├── cache-manager.tsx            # Cache controls
    └── governance-panel.tsx         # Content approval
```

### Enhanced Existing Components
```
ui/src/components/bi/
├── editor/
│   ├── global-filters-panel.tsx     # NEW: Filter UI
│   └── cross-filter-manager.tsx     # NEW: Chart linking
├── charts/
│   └── drill-down-handler.tsx       # NEW: Click navigation
└── dashboard-viewer.tsx             # ENHANCE: Read-only mode
```

---

## Implementation Phases

### Phase 1: Foundation (P0)
- [ ] Query caching with Redis
- [ ] Global filters UI integration
- [ ] Dashboard sharing (public links)
- [ ] CSV/Excel export
- [ ] Dashboard permissions (GBAC integration)

### Phase 2: Self-Service (P1)
- [ ] Semantic layer (metrics & dimensions)
- [ ] Scheduled auto-refresh
- [ ] Email report delivery
- [ ] Drill-down navigation
- [ ] Cross-chart filtering

### Phase 3: Collaboration (P2)
- [ ] Alert thresholds & notifications
- [ ] Slack/webhook integration
- [ ] PDF export
- [ ] Embedded analytics (iframe + SDK)
- [ ] Dashboard comments

### Phase 4: AI & Analytics (P3)
- [ ] Natural language queries (Claude API)
- [ ] AI chart suggestions
- [ ] Chart/dashboard summarization
- [ ] Anomaly detection (basic)
- [ ] Usage analytics dashboard

### Phase 5: Advanced (P4)
- [ ] Predictive analytics
- [ ] Statistical analysis functions
- [ ] Custom chart plugins
- [ ] Mobile optimization
- [ ] Real-time streaming

---

## Technology Recommendations

| Component | Recommendation | Rationale |
|-----------|---------------|-----------|
| **Query Cache** | Redis | Industry standard, TTL support, cluster-ready |
| **PDF Export** | Playwright + PDF | Headless browser for accurate rendering |
| **Email** | Resend or SendGrid | Modern APIs, templates |
| **Alerts** | Celery Beat + Redis | Existing Python stack, cron scheduling |
| **AI** | Claude API | Already integrated in Catalyst |
| **Embedding** | React SDK | Reuse existing components |
| **Real-time** | SSE (Server-Sent Events) | Simpler than WebSockets for dashboards |

---

## Differentiation Strategy

| Tool | Weakness | Catalyst Opportunity |
|------|----------|---------------------|
| Superset | Complex setup, steep learning curve | **Simple self-hosted, Iceberg-native** |
| Metabase | Limited data lake support | **Native Iceberg + Parquet** |
| Lightdash | dbt-only, no raw SQL | **SQL-first + visual builder** |
| Chartbrew | Limited enterprise features | **GBAC, audit logging** |
| SPSS | Expensive, outdated UI | **Modern React UI, open source** |

**Catalyst Analytics USP**:
> "The only open-source analytics platform with native Apache Iceberg support, built for modern data lakehouses"

---

## Summary

### What You Have
- Solid dashboard/chart foundation (20+ viz types)
- SQL query engine (DuckDB + Iceberg)
- Visual query builder
- Dashboard versioning

### What You Need (Priority Order)
1. **P0**: Caching, sharing, exports, permissions, global filters
2. **P1**: Semantic layer, drill-down, cross-filtering, scheduled refresh
3. **P2**: Alerts, embedding, collaboration
4. **P3**: AI assistant, anomaly detection
5. **P4**: Advanced statistics, predictive analytics

### Estimated Total Effort
- **MVP (P0)**: 4-6 weeks
- **Full Self-Service (P0-P1)**: 8-12 weeks
- **Enterprise Ready (P0-P2)**: 12-16 weeks
- **AI-Powered (P0-P3)**: 16-22 weeks

---

## References

- [Apache Superset](https://superset.apache.org/)
- [Metabase](https://www.metabase.com/)
- [Lightdash](https://www.lightdash.com/)
- [Chartbrew](https://chartbrew.com/)
- [IBM SPSS Statistics](https://www.ibm.com/products/spss-statistics)
