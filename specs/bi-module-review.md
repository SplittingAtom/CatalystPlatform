# BI Module Specification Review

**Reviewer**: Architect Agent
**Date**: 2026-01-19
**Spec Version**: 1.0
**Status**: Review Complete

---

## Executive Summary

The BI module specification is **well-structured and comprehensive**, demonstrating solid understanding of the existing Catalyst architecture and thoughtful planning for the new module. The spec appropriately leverages existing components (SQL Editor, Visual Builder, Query infrastructure) and follows established patterns.

**Overall Assessment**: **APPROVE WITH RECOMMENDATIONS**

The specification is ready for implementation with the following caveats:
- Address the authentication gap before Phase 5 (Sharing)
- Add query result caching to Phase 1 to avoid performance issues
- Consider WebSocket for auto-refresh instead of polling
- Add explicit error boundaries for chart rendering failures

**Estimated Implementation Risk**: Medium
**Timeline Assessment**: Realistic for an experienced team, may need 1-2 buffer weeks

---

## Strengths

### 1. Excellent Component Reuse Strategy
The spec correctly identifies and plans to reuse existing components:
- SQL Editor (`ui/src/components/query/sql-editor.tsx`)
- Visual Builder (`ui/src/components/query/visual-builder/`)
- Table Tree (`ui/src/components/query/table-tree.tsx`)
- Results Panel (`ui/src/components/query/results-panel.tsx`)
- API client patterns (`ui/src/lib/api.ts`)

This reduces implementation time by approximately 30% and maintains UI consistency.

### 2. Well-Defined Data Model
The PostgreSQL schema is thoughtfully designed with:
- Proper foreign key relationships and cascading deletes
- JSONB columns for flexible configuration (layout, filters, settings)
- Appropriate indexes for common query patterns
- Clear separation between dashboards, charts, share links, and templates

### 3. Clear Phase-Based Implementation
The 8-week rollout is logically structured:
- Foundation first (Weeks 1-2): Database + basic CRUD
- Core functionality (Weeks 3-5): Chart builder + visualizations
- Advanced features (Weeks 6-8): Sharing + polish

### 4. Thoughtful Security Considerations
The spec addresses:
- Cryptographically secure 64-character share tokens
- Query timeouts (30s default) and result size limits (100k rows)
- Rate limiting (100 req/min per token) on share links
- No PII in URLs (uses UUIDs, not names)
- Audit logging for share link operations

### 5. Good Integration with Existing Query Infrastructure
Leveraging `POST /query/sql` for chart execution maintains a single query execution path and ensures DuckDB integration works consistently.

---

## Areas of Concern

### CRITICAL

#### C1: Authentication Dependency Not Resolved
**Severity**: Critical
**Impact**: Blocks Phase 5 (Sharing) and creates ownership ambiguity
**Affects**: `bi_dashboards.owner_id`, `bi_share_links.created_by`, dashboard filtering

The spec acknowledges "Authentication is not implemented initially" but proceeds to design:
- `owner_id` fields in database schema
- Dashboard ownership concepts ("My Dashboards" vs "Shared with Me")
- Share link permission levels ('view', 'interact', 'export')
- Created-by tracking

**Problem**: Without authentication:
- Any user can delete any dashboard
- Share links have no creator accountability
- `owner_id` columns will be NULL, breaking future auth migration
- No way to implement "My Dashboards" vs "Shared with Me" filtering

**Recommendation**:
1. Implement basic authentication before BI module, OR
2. Add a simplified "browser fingerprint" mode with localStorage fallback for Phase 1-4, OR
3. Defer share links to a future phase contingent on auth implementation

---

### HIGH

#### H1: No Query Caching in Phase 1
**Severity**: High
**Impact**: Poor dashboard load performance, excessive database load
**Location**: Caching Strategy section

The spec states:
> **Phase 1:** No caching (always fresh data)

With 6+ charts per dashboard (as shown in UI mockups), each executing DuckDB queries on load:
- 6+ queries per dashboard view
- User-perceived latency of 2-5 seconds per dashboard
- Repeated loads hammer the query engine
- No protection against dashboard refresh storms

**Recommendation**:
Implement at minimum client-side caching with `stale-while-revalidate` pattern in Phase 1:

```typescript
// ui/src/lib/bi-cache.ts
const CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutes

export function useCachedChartData(chart: Chart) {
  return useSWR(
    ['chart', chart.id, chart.dataSource.query],
    () => executeChartQuery(chart),
    { revalidateOnFocus: false, dedupingInterval: 60000 }
  );
}
```

#### H2: Auto-Refresh via Polling is Inefficient
**Severity**: High
**Impact**: Unnecessary API load, delayed updates
**Affects**: Success metric "100+ concurrent dashboards without degradation"

The spec implies polling for auto-refresh but doesn't specify the mechanism. With 100 concurrent dashboards at 30-second intervals:
- ~3 requests/second per dashboard = 300+ requests/second total
- Each request may execute multiple chart queries
- Browser tab visibility is not considered

**Recommendation**:
Use WebSocket or Server-Sent Events (SSE) for push-based updates. Alternatively, implement smart polling with:
- Tab visibility detection (pause when hidden)
- Exponential backoff on errors
- Conditional requests (If-None-Match)

#### H3: Missing Error Boundaries for Charts
**Severity**: High
**Impact**: Single chart failure crashes entire dashboard
**Location**: Frontend Component Hierarchy

The spec doesn't address what happens when:
- A chart query fails (table deleted, permission revoked, SQL error)
- Chart rendering throws an error (invalid data shape, missing columns)
- Network timeout occurs during chart load

**Recommendation**:
Wrap each `ChartWidget` in React Error Boundary:

```typescript
// ui/src/components/bi/chart-error-boundary.tsx
export function ChartErrorBoundary({ chartId, children }: Props) {
  return (
    <ErrorBoundary
      fallback={({ error, resetErrorBoundary }) => (
        <ChartErrorCard
          error={error.message}
          chartId={chartId}
          onRetry={resetErrorBoundary}
        />
      )}
    >
      {children}
    </ErrorBoundary>
  );
}
```

---

### MEDIUM

#### M1: Recharts Limitations May Block Phase 2 Charts
**Severity**: Medium
**Impact**: May require library switch mid-project
**Location**: Technical Decisions - Charting Library

Phase 2 charts include: Heatmap, Funnel, Sankey, Candlestick, Radar, Waterfall

Recharts support status:
| Chart Type | Recharts Support |
|------------|------------------|
| Heatmap | No (third-party required) |
| Funnel | No |
| Sankey | No |
| Candlestick | No (custom implementation needed) |
| Radar | Yes |
| Waterfall | No |

**Recommendation**:
Either:
1. Use Nivo from the start (~150KB gzipped, but complete chart support)
2. Accept Recharts with clear Phase 2 scope reduction (Radar only)
3. Build a chart abstraction layer allowing multiple backends

#### M2: Global Filters SQL Injection Risk
**Severity**: Medium
**Impact**: Security vulnerability
**Location**: GlobalFilter interface

The spec doesn't describe how filters are applied to chart SQL queries. If filters are string-concatenated into SQL, SQL injection is possible.

**Recommendation**:
1. Use parameterized queries via DuckDB's prepared statements
2. Whitelist-validate column names against actual table schema

#### M3: Missing Optimistic Updates for Dashboard Editor
**Severity**: Medium
**Impact**: Sluggish editing experience
**Location**: Dashboard Editor section

The spec doesn't mention optimistic updates for drag-resize operations in react-grid-layout. Every layout change would require API roundtrip before visual feedback.

**Recommendation**:
Implement optimistic updates with debounced persistence.

#### M4: No Versioning for Dashboards
**Severity**: Medium
**Impact**: No recovery from accidental changes
**Location**: Open Questions section

The spec lists "Should we support dashboard version history?" as an open question, but this should be a Phase 1 requirement given:
- Complex dashboards take significant time to build
- Accidental chart deletions are common
- The platform already has versioning patterns (see configuration system)

**Recommendation**:
Add `bi_dashboard_versions` table following the config versioning pattern.

#### M5: Chart Data Source Type Mismatch Risk
**Severity**: Medium
**Impact**: Runtime errors when chart expects different data shape
**Location**: ChartConfig interface

There's no validation that the data source query returns compatible columns for the chart type.

**Recommendation**:
Add schema validation when saving charts.

---

### LOW

#### L1: Thumbnail Generation Complexity
**Severity**: Low
**Impact**: Delayed Phase 6 completion

**Recommendation**: Start with static placeholder images per chart type. Add real thumbnails as a post-Phase 6 enhancement.

#### L2: react-grid-layout Learning Curve
**Severity**: Low
**Impact**: Minor implementation delays

**Recommendation**: Allocate 2-3 days in Week 1 for a proof-of-concept.

#### L3: Export to PDF/PNG Complexity
**Severity**: Low
**Impact**: "Could Have" feature may slip

**Recommendation**: Keep as Could Have. Consider client-side approach first with quality disclaimer.

#### L4: Missing Loading States for Chart Builder
**Severity**: Low
**Impact**: Poor UX during query preview

**Recommendation**: Add skeleton loaders and progressive rendering to chart builder components.

---

## Specific Recommendations

### Architecture Changes

1. **Add Query Result Service Layer** - Create a dedicated service for chart query execution with caching
2. **Implement Chart Component Registry** - Centralized registry for chart type to component mapping
3. **Add Dashboard State Machine** - Explicit states for loading, editing, saving, error

### API Changes

1. **Add Batch Chart Execution Endpoint** - `POST /bi/dashboards/{id}/execute-all` for parallel chart execution
2. **Add Share Link Pre-validation Endpoint** - `GET /bi/shared/{token}/validate` before loading full dashboard

### Database Changes

1. **Add Composite Index** - `idx_bi_charts_dashboard_created` for chart lookups
2. **Add Partial Index** - `idx_bi_share_links_active` for active share link lookups
3. **Add Query Hash** - For cache key generation

### Frontend Dependencies

Add to `ui/package.json`:

```json
{
  "dependencies": {
    "react-grid-layout": "^1.4.4",
    "recharts": "^2.12.0",
    "react-error-boundary": "^4.0.13",
    "swr": "^2.2.0"
  }
}
```

---

## Questions Requiring Answers

### Must Answer Before Implementation

| # | Question | Impact | Suggested Answer |
|---|----------|--------|------------------|
| 1 | **When will basic authentication be available?** | Blocks Phase 5 | Implement simple session-based auth in parallel |
| 2 | **Is PostgreSQL mandatory for BI module?** | Architecture decision | Yes - JSONB support required |
| 3 | **What is the maximum chart query timeout?** | UX impact | 15s for charts, 30s for reports |
| 4 | **Should there be a limit on charts per dashboard?** | Performance | Max 25 charts in Phase 1 |

### Should Answer Before Implementation

| # | Question | Impact | Suggested Answer |
|---|----------|--------|------------------|
| 5 | Where do pre-built templates come from? | Phase 6 scope | Start with 3-5 manual templates |
| 6 | Should concurrent editors see each other's changes? | Collaboration | No - last-write-wins for Phase 1 |
| 7 | Should clicking chart data drill down/filter? | Component design | Yes - defer to Phase 2 |

---

## Implementation Complexity Assessment

| Phase | Spec Duration | Revised Estimate | Delta | Notes |
|-------|---------------|------------------|-------|-------|
| Phase 1: Foundation | 2 weeks | 2 weeks | 0 | Database + CRUD is straightforward |
| Phase 2: Chart Builder | 2 weeks | 2.5 weeks | +0.5 | Dialog complexity; Visual Builder integration |
| Phase 3: Visualizations | 1 week | 1 week | 0 | Recharts integration is well-documented |
| Phase 4: Dashboard Features | 1 week | 1.5 weeks | +0.5 | react-grid-layout quirks; global filters |
| Phase 5: Sharing | 1 week | 1.5 weeks | +0.5 | Auth dependency; security testing |
| Phase 6: Polish | 1 week | 1 week | 0 | Templates are simpler than expected |

**Spec Total**: 8 weeks
**Revised Total**: 9.5 weeks
**Recommendation**: Add 2-week buffer OR reduce scope (defer templates to post-launch)

---

## Conclusion

The BI module specification demonstrates strong architectural thinking and good understanding of the Catalyst AI Datalake. The component reuse strategy is excellent, and the phased implementation approach is sound.

**Key Risks to Address**:
1. **Authentication gap** - Must be resolved before sharing features (Phase 5)
2. **Performance without caching** - Add basic caching from Phase 1
3. **Charting library limitations** - Accept Recharts scope or evaluate Nivo

**Recommended Pre-Implementation Steps**:
1. Resolve authentication timeline with stakeholders (1 day)
2. Add caching to Phase 1 requirements document (0.5 days)
3. Create react-grid-layout proof-of-concept (2 days)
4. Evaluate Recharts vs Nivo with sample charts (1 day)
5. Set up PostgreSQL BI schema with migrations (0.5 days)

**Approval Status**: **APPROVED WITH CONDITIONS**

The specification is approved for implementation contingent on:
- [ ] Authentication plan documented
- [ ] Caching added to Phase 1 scope
- [ ] Max charts per dashboard limit defined (recommend: 25)
- [ ] Query timeout limit defined (recommend: 15s)

---

## Summary of Findings

| Category | Count | Most Critical |
|----------|-------|---------------|
| Critical | 1 | Authentication dependency |
| High | 3 | No caching, polling inefficiency, missing error boundaries |
| Medium | 5 | Recharts limits, SQL injection risk, no versioning |
| Low | 4 | Thumbnail generation, learning curve, export complexity |

---

*Architectural review completed on 2026-01-19*
*Reviewer: Architect Agent*
*Next review milestone: End of Phase 2*
